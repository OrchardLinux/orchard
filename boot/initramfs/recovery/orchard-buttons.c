/* orchard-buttons: the device's buttons on every system built on Orchard,
 * from the first boot, with or without a desktop (docs/buttons.md).
 *
 *   Power, screen lit:   asks every session to lock (`loginctl lock-sessions`,
 *                        where logind runs) and turns the screen off.
 *   Power or Home, dark: turns the screen on again.
 *   Home, screen lit:    shows or hides the console's touch keyboard
 *                        (orchard-keyboard, docs/keyboards.md).
 *   Volume Up and Down:  step the speaker volume, on the press and its repeats.
 *   Both volume keys:    pressed together, also show or hide the touch
 *                        keyboard, on every board, Home button or not; the
 *                        second key's step takes back the first's.
 *
 * It acts on the press itself, in this one small process, so nothing busy or
 * hung can delay a lock or a volume change. It never shuts down, restarts or
 * suspends, and it never grabs a device: whatever else reads the keys still
 * sees them.
 *
 * The screen goes off the console's way, which works with no compositor and
 * never fights one: every backlight off (bl_power, brightness 0) and the
 * framebuffer consoles blanked (FBIOBLANK; DRM's fbdev emulation ignores it
 * while a compositor holds the display). The speaker volume is the board's
 * playback volume control that /usr/lib/orchard/speaker-volume names
 * (written by the platform layer): the speakers' hardware volume where the
 * board's UCM profile sets one, up to the level it sets; else the software
 * volume of the speaker card's ALSA default device (a softvol control, which
 * this creates as alsa-lib would while nothing has played yet). A sound
 * server plays past that default device, so under PipeWire its own volume
 * stays the one in charge.
 *
 * A desktop that handles the buttons itself makes this step aside: it holds
 * logind's standard handle-power-key block inhibitor (GNOME and KDE do), or
 * masks orchard-buttons.service. While such an inhibitor is held, no button
 * does anything here.
 *
 * `orchard-buttons --test` reads commands on standard input and prints the
 * decisions, for tests on any computer (tests/test_buttons.py).
 */
#define _DEFAULT_SOURCE
#define _GNU_SOURCE

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

#ifdef __linux__
#include <poll.h>
#include <sys/inotify.h>
#include <sys/ioctl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <sound/asound.h>
#endif

/* Key codes (linux/input-event-codes.h), here so the logic builds anywhere. */
enum {
	CODE_EV_KEY = 1,
	CODE_HOME = 102,
	CODE_VOLUMEDOWN = 114,
	CODE_VOLUMEUP = 115,
	CODE_POWER = 116,
	CODE_HOMEPAGE = 172,
};

enum action { ACT_NONE, ACT_SLEEP, ACT_WAKE, ACT_VOLUME_UP, ACT_VOLUME_DOWN, ACT_KEYBOARD };

static const char *action_name(enum action a)
{
	switch (a) {
	case ACT_SLEEP: return "sleep";
	case ACT_WAKE: return "wake";
	case ACT_VOLUME_UP: return "volume-up";
	case ACT_VOLUME_DOWN: return "volume-down";
	case ACT_KEYBOARD: return "keyboard";
	default: return "none";
	}
}

/* What one key event does. VALUE is the kernel's: 1 press, 2 repeat, 0
 * release. Power and Home act on the press, never on a repeat or the
 * release: holding Power does nothing more. Volume steps on the press and
 * on every repeat. Apple's Home button is KEY_HOMEPAGE; a keyboard's Home
 * key (KEY_HOME) only wakes a dark screen, as any key would want to, and
 * never takes the touch keyboard away from a line being edited. */
static enum action decide(int code, int value, bool lit)
{
	switch (code) {
	case CODE_POWER:
		if (value != 1)
			return ACT_NONE;
		return lit ? ACT_SLEEP : ACT_WAKE;
	case CODE_HOMEPAGE:
		if (value != 1)
			return ACT_NONE;
		return lit ? ACT_KEYBOARD : ACT_WAKE;
	case CODE_HOME:
		return value == 1 && !lit ? ACT_WAKE : ACT_NONE;
	case CODE_VOLUMEUP:
		return value == 1 || value == 2 ? ACT_VOLUME_UP : ACT_NONE;
	case CODE_VOLUMEDOWN:
		return value == 1 || value == 2 ? ACT_VOLUME_DOWN : ACT_NONE;
	default:
		return ACT_NONE;
	}
}

/* A volume key pressed while the other one is held: the touch keyboard's
 * chord, which every board has. HELD is the other volume key's state. */
static bool keyboard_chord(int code, int value, bool other_held)
{
	return value == 1 && other_held && (code == CODE_VOLUMEUP || code == CODE_VOLUMEDOWN);
}

/* Steps land on multiples of 5 %: 12 % goes up to 15 % and down to 10 %
 * (as Omarchy A's omarchy-powerd steps). */
static int volume_step(int percent, int steps)
{
	for (; steps != 0; steps += steps > 0 ? -1 : 1) {
		percent = steps > 0 ? percent / 5 * 5 + 5 : (percent + 4) / 5 * 5 - 5;
		if (percent > 100)
			percent = 100;
		if (percent < 0)
			percent = 0;
	}
	return percent;
}

/* A control's raw values as a volume: MIN is silence (0 %), FLOOR to CAP
 * the audible range (1 to 100 %), linear in raw steps. FLOOR is MIN where
 * the control says nothing of its decibels. */
static int volume_percent(long raw, long min, long floor, long cap)
{
	if (raw <= min || cap <= floor)
		return raw <= min ? 0 : 100;
	long percent = ((raw - floor) * 100 + (cap - floor) / 2) / (cap - floor);
	if (percent < 1)
		percent = 1;
	return percent > 100 ? 100 : (int)percent;
}

static long volume_raw(int percent, long min, long floor, long cap)
{
	if (percent <= 0)
		return min;
	if (percent >= 100 || cap <= floor)
		return cap;
	return floor + ((cap - floor) * percent + 50) / 100;
}

/* The bottom of the audible range: 50 dB below CAP for a control whose
 * decibels per raw step (STEP_CDB, hundredths of a dB) are known. */
#define AUDIBLE_RANGE_CDB 5000
static long volume_floor(long min, long cap, long step_cdb)
{
	if (step_cdb <= 0)
		return min;
	long floor = cap - AUDIBLE_RANGE_CDB / step_cdb;
	return floor < min ? min : floor;
}

/* Whether one of logind's inhibitor records (/run/systemd/inhibit/ID)
 * blocks the power key: a desktop that handles it. */
static bool inhibits_buttons(const char *text)
{
	bool what = false, block = false;
	const char *line = text;
	while (line && *line) {
		const char *end = strchr(line, '\n');
		size_t length = end ? (size_t)(end - line) : strlen(line);
		if (length > 5 && strncmp(line, "WHAT=", 5) == 0) {
			const char *p = line + 5, *stop = line + length;
			while (p < stop) {
				const char *colon = memchr(p, ':', (size_t)(stop - p));
				size_t word = colon ? (size_t)(colon - p) : (size_t)(stop - p);
				if (word == 16 && strncmp(p, "handle-power-key", 16) == 0)
					what = true;
				p += word + 1;
			}
		} else if (length >= 10 && strncmp(line, "MODE=block", 10) == 0) {
			block = true;   /* block, or block-weak */
		}
		line = end ? end + 1 : NULL;
	}
	return what && block;
}

/* One line of /usr/lib/orchard/speaker-volume: the card's driver and long
 * name, as UCM finds its profile, the control and the highest value it
 * takes, then "software" for the softvol control of the card's ALSA default
 * device. Returns whether LINE is such a line for DRIVER and LONGNAME. */
struct speaker_control {
	char name[44];
	long cap;
	bool software;
};

static bool speaker_line(const char *line, const char *driver, const char *longname,
			 struct speaker_control *out)
{
	char copy[512];
	if (line[0] == '#' || strlen(line) >= sizeof(copy))
		return false;
	strcpy(copy, line);
	copy[strcspn(copy, "\r\n")] = '\0';
	char *fields[5] = { NULL };
	char *p = copy;
	for (int i = 0; p && i < 5; i++) {
		fields[i] = p;
		char *tab = strchr(p, '\t');
		if (tab)
			*tab = '\0';
		p = tab ? tab + 1 : NULL;
	}
	if (p || !fields[3] || (fields[4] && strcmp(fields[4], "software") != 0))
		return false;
	if (strcmp(fields[0], driver) != 0 || strcmp(fields[1], longname) != 0)
		return false;
	if (strlen(fields[2]) >= sizeof(out->name) || !fields[2][0])
		return false;
	char *end = NULL;
	errno = 0;
	long cap = strtol(fields[3], &end, 10);
	if (errno || end == fields[3] || *end || cap < 0)
		return false;
	strcpy(out->name, fields[2]);
	out->cap = cap;
	out->software = fields[4] != NULL;
	return true;
}

/* The softvol control of a card's ALSA default device, as alsa-lib's softvol
 * PCM makes it (pcm_softvol.c, add_user_ctl) with the settings of orchard's
 * card configuration (/usr/share/alsa/cards/DRIVER.conf): two channels, 0 to
 * 255 in 0.2 dB steps from -51 dB, 0 silent, 255 at 0 dB, the level it
 * starts at. Made the same way, alsa-lib takes it as its own. */
#define SOFTVOL_CHANNELS 2
#define SOFTVOL_MAX 255
#define SOFTVOL_MIN_CDB (-5100)
#define SOFTVOL_STEP_CDB 20

/* --------------------------------------------------------------------- */

static int run_tests(void)
{
	char line[1024];
	while (fgets(line, sizeof(line), stdin)) {
		char command[32];
		if (sscanf(line, "%31s", command) != 1)
			continue;
		if (strcmp(command, "key") == 0) {
			int lit, code, value;
			if (sscanf(line, "key %d %d %d", &lit, &code, &value) != 3)
				return 2;
			printf("%s\n", action_name(decide(code, value, lit != 0)));
		} else if (strcmp(command, "chord") == 0) {
			int code, value, held;
			if (sscanf(line, "chord %d %d %d", &code, &value, &held) != 3)
				return 2;
			printf("%s\n", keyboard_chord(code, value, held != 0) ? "keyboard" : "no");
		} else if (strcmp(command, "step") == 0) {
			int percent, steps;
			if (sscanf(line, "step %d %d", &percent, &steps) != 2)
				return 2;
			printf("%d\n", volume_step(percent, steps));
		} else if (strcmp(command, "volume") == 0) {
			/* volume RAW MIN CAP STEP_CDB STEPS: the new raw value */
			long raw, min, cap, step_cdb;
			int steps;
			if (sscanf(line, "volume %ld %ld %ld %ld %d", &raw, &min, &cap, &step_cdb, &steps) != 5)
				return 2;
			long floor = volume_floor(min, cap, step_cdb);
			int percent = volume_step(volume_percent(raw, min, floor, cap), steps);
			printf("%ld %d\n", volume_raw(percent, min, floor, cap), percent);
		} else if (strcmp(command, "inhibit") == 0) {
			/* inhibit TEXT, with \n for line breaks */
			char text[1024];
			size_t n = 0;
			for (const char *p = line + 8; *p && *p != '\n' && n + 1 < sizeof(text); p++) {
				if (p[0] == '\\' && p[1] == 'n') {
					text[n++] = '\n';
					p++;
				} else {
					text[n++] = *p;
				}
			}
			text[n] = '\0';
			printf("%s\n", inhibits_buttons(text) ? "yes" : "no");
		} else if (strcmp(command, "table") == 0) {
			/* table DRIVER|LONGNAME|LINE, the line's tabs as | too */
			char rest[1024];
			snprintf(rest, sizeof(rest), "%s", line + 6);
			rest[strcspn(rest, "\n")] = '\0';
			char *driver = rest, *bar = strchr(rest, '|');
			if (!bar)
				return 2;
			*bar = '\0';
			char *longname = bar + 1;
			bar = strchr(longname, '|');
			if (!bar)
				return 2;
			*bar = '\0';
			char *entry = bar + 1;
			for (char *p = entry; *p; p++)
				if (*p == '|')
					*p = '\t';
			struct speaker_control control;
			if (speaker_line(entry, driver, longname, &control))
				printf("%s %ld%s\n", control.name, control.cap,
				       control.software ? " software" : "");
			else
				printf("no\n");
		} else {
			return 2;
		}
		fflush(stdout);
	}
	return 0;
}

#ifdef __linux__

#define INPUT_DIR "/dev/input"
#define BACKLIGHT_DIR "/sys/class/backlight"
#define SPEAKER_TABLE "/usr/lib/orchard/speaker-volume"
#define INHIBIT_DIR "/run/systemd/inhibit"
#define KEYBOARD_COMMAND "/usr/bin/orchard-keyboard"
#define MAX_INPUTS 32
#define MAX_BACKLIGHTS 8

/* The kernel's input_event as it reads on this machine: two longs of time
 * (32-bit on ARMv7 whatever this program's time_t is), then type, code and
 * value. */
struct raw_event {
	unsigned long sec;
	unsigned long usec;
	uint16_t type;
	uint16_t code;
	int32_t value;
};

struct input {
	int fd;
	char name[32];
};

static struct input inputs[MAX_INPUTS];
static int input_count;
static bool lit = true;
static bool volume_up_held, volume_down_held;
static volatile sig_atomic_t stopping;

static struct {
	char name[NAME_MAX + 1];
	long level;
} saved[MAX_BACKLIGHTS];
static int saved_count;

static void say(const char *format, ...) __attribute__((format(printf, 1, 2)));
static void say(const char *format, ...)
{
	va_list ap;
	va_start(ap, format);
	vfprintf(stderr, format, ap);
	va_end(ap);
	fputc('\n', stderr);
}

static bool read_long(const char *path, long *out)
{
	char text[32];
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return false;
	ssize_t n = read(fd, text, sizeof(text) - 1);
	close(fd);
	if (n <= 0)
		return false;
	text[n] = '\0';
	char *end = NULL;
	errno = 0;
	*out = strtol(text, &end, 10);
	return !errno && end != text;
}

static void write_long(const char *path, long value)
{
	char text[32];
	int length = snprintf(text, sizeof(text), "%ld\n", value);
	int fd = open(path, O_WRONLY | O_CLOEXEC);
	if (fd < 0)
		return;
	if (write(fd, text, (size_t)length) < 0 && errno != EINVAL)
		say("cannot write %s: %s", path, strerror(errno));
	close(fd);
}

static long *saved_level(const char *name)
{
	for (int i = 0; i < saved_count; i++)
		if (strcmp(saved[i].name, name) == 0)
			return &saved[i].level;
	if (saved_count == MAX_BACKLIGHTS)
		return NULL;
	snprintf(saved[saved_count].name, sizeof(saved[0].name), "%s", name);
	saved[saved_count].level = 0;
	return &saved[saved_count++].level;
}

static void backlights(bool on)
{
	DIR *dir = opendir(BACKLIGHT_DIR);
	if (!dir)
		return;
	struct dirent *entry;
	while ((entry = readdir(dir))) {
		if (entry->d_name[0] == '.')
			continue;
		char path[PATH_MAX];
		long *level = saved_level(entry->d_name);
		if (!level)
			continue;
		if (on) {
			snprintf(path, sizeof(path), BACKLIGHT_DIR "/%s/bl_power", entry->d_name);
			write_long(path, FB_BLANK_UNBLANK);
			long value = *level, maximum = 0;
			snprintf(path, sizeof(path), BACKLIGHT_DIR "/%s/max_brightness", entry->d_name);
			if (value <= 0 && read_long(path, &maximum))
				value = maximum > 1 ? maximum / 2 : maximum;
			snprintf(path, sizeof(path), BACKLIGHT_DIR "/%s/brightness", entry->d_name);
			if (value > 0)
				write_long(path, value);
		} else {
			long value = 0;
			snprintf(path, sizeof(path), BACKLIGHT_DIR "/%s/brightness", entry->d_name);
			if (read_long(path, &value) && value > 0)
				*level = value;
			write_long(path, 0);
			snprintf(path, sizeof(path), BACKLIGHT_DIR "/%s/bl_power", entry->d_name);
			write_long(path, FB_BLANK_POWERDOWN);
		}
	}
	closedir(dir);
}

static void framebuffers(bool on)
{
	for (int i = 0; i < 8; i++) {
		char path[32];
		snprintf(path, sizeof(path), "/dev/fb%d", i);
		int fd = open(path, O_RDWR | O_CLOEXEC);
		if (fd < 0)
			continue;
		/* Refused while a compositor holds the display: then it is its own. */
		(void)ioctl(fd, FBIOBLANK, on ? FB_BLANK_UNBLANK : FB_BLANK_POWERDOWN);
		close(fd);
	}
}

static void screen(bool on)
{
	if (on) {
		framebuffers(true);
		backlights(true);
	} else {
		backlights(false);
		framebuffers(false);
	}
	lit = on;
	say("%s", on ? "screen on" : "screen off");
}

/* Dark already when this starts (restarted while the screen was off). */
static bool screen_dark(void)
{
	DIR *dir = opendir(BACKLIGHT_DIR);
	if (!dir)
		return false;
	bool dark = false;
	struct dirent *entry;
	while ((entry = readdir(dir))) {
		if (entry->d_name[0] == '.')
			continue;
		char path[PATH_MAX];
		long power = 0;
		snprintf(path, sizeof(path), BACKLIGHT_DIR "/%s/bl_power", entry->d_name);
		if (read_long(path, &power) && power != FB_BLANK_UNBLANK)
			dark = true;
	}
	closedir(dir);
	return dark;
}

/* Every session locks, where logind runs; a system without it has none. */
static void lock_sessions(void)
{
	if (access("/run/systemd/seats", F_OK) != 0)
		return;
	pid_t pid = fork();
	if (pid < 0) {
		say("cannot start loginctl: %s", strerror(errno));
		return;
	}
	if (pid == 0) {
		signal(SIGCHLD, SIG_DFL);   /* an ignored SIGCHLD would outlive exec */
		char *const argv[] = { "loginctl", "lock-sessions", NULL };
		execv("/usr/bin/loginctl", argv);
		execv("/bin/loginctl", argv);
		_exit(127);
	}
	say("lock requested");
}

/* The touch keyboard on the console: shown if hidden, hidden if shown
 * (orchard-keyboard, docs/keyboards.md). Not waited for. */
static void toggle_keyboard(void)
{
	if (access(KEYBOARD_COMMAND, X_OK) != 0)
		return;
	pid_t pid = fork();
	if (pid < 0) {
		say("cannot start orchard-keyboard: %s", strerror(errno));
		return;
	}
	if (pid == 0) {
		signal(SIGCHLD, SIG_DFL);
		char *const argv[] = { "orchard-keyboard", "toggle", NULL };
		execv(KEYBOARD_COMMAND, argv);
		_exit(127);
	}
	say("touch keyboard shown or hidden");
}

static bool desktop_owns_buttons(void)
{
	DIR *dir = opendir(INHIBIT_DIR);
	if (!dir)
		return false;
	bool owned = false;
	struct dirent *entry;
	while (!owned && (entry = readdir(dir))) {
		size_t length = strlen(entry->d_name);
		if (entry->d_name[0] == '.' || (length > 4 && strcmp(entry->d_name + length - 4, ".ref") == 0))
			continue;
		char path[PATH_MAX], text[4096];
		snprintf(path, sizeof(path), INHIBIT_DIR "/%s", entry->d_name);
		int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
		if (fd < 0)
			continue;
		struct stat info;
		ssize_t n = fstat(fd, &info) == 0 && S_ISREG(info.st_mode) ? read(fd, text, sizeof(text) - 1) : -1;
		close(fd);
		if (n > 0) {
			text[n] = '\0';
			owned = inhibits_buttons(text);
		}
	}
	closedir(dir);
	return owned;
}

/* Adds the softvol control NAME to the card, as alsa-lib's softvol does on
 * the first open of the card's default device. Returns whether it is there. */
static bool add_software_volume(int fd, int card, const char *name)
{
	struct snd_ctl_elem_info element;
	memset(&element, 0, sizeof(element));
	element.id.iface = SNDRV_CTL_ELEM_IFACE_MIXER;
	snprintf((char *)element.id.name, sizeof(element.id.name), "%s", name);
	element.type = SNDRV_CTL_ELEM_TYPE_INTEGER;
	element.access = SNDRV_CTL_ELEM_ACCESS_READWRITE | SNDRV_CTL_ELEM_ACCESS_TLV_READWRITE |
			 SNDRV_CTL_ELEM_ACCESS_USER;
	element.owner = 1;
	element.count = SOFTVOL_CHANNELS;
	element.value.integer.min = 0;
	element.value.integer.max = SOFTVOL_MAX;
	if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_ADD, &element) < 0) {
		if (errno == EBUSY)
			return true;   /* alsa-lib made it meanwhile */
		say("card %d: cannot add %s: %s", card, name, strerror(errno));
		return false;
	}
	unsigned int buffer[2 + 4];
	struct snd_ctl_tlv *tlv = (struct snd_ctl_tlv *)buffer;
	tlv->numid = element.id.numid;
	tlv->length = 4 * sizeof(unsigned int);
	tlv->tlv[0] = 1;   /* SNDRV_CTL_TLVT_DB_SCALE */
	tlv->tlv[1] = 2 * sizeof(unsigned int);
	tlv->tlv[2] = (unsigned int)SOFTVOL_MIN_CDB;
	tlv->tlv[3] = SOFTVOL_STEP_CDB;
	if (ioctl(fd, SNDRV_CTL_IOCTL_TLV_WRITE, tlv) < 0)
		say("card %d: cannot describe %s: %s", card, name, strerror(errno));
	struct snd_ctl_elem_value value;
	memset(&value, 0, sizeof(value));
	value.id = element.id;
	for (int i = 0; i < SOFTVOL_CHANNELS; i++)
		value.value.integer.value[i] = SOFTVOL_MAX;
	if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_WRITE, &value) < 0)
		say("card %d: cannot set %s: %s", card, name, strerror(errno));
	say("card %d: added %s", card, name);
	return true;
}

/* One step of CONTROL on the card, between silence and its highest level.
 * Returns whether it changed. */
static bool step_control(int fd, int card, const struct speaker_control *control, int steps)
{
	struct snd_ctl_elem_info element;
	memset(&element, 0, sizeof(element));
	element.id.iface = SNDRV_CTL_ELEM_IFACE_MIXER;
	snprintf((char *)element.id.name, sizeof(element.id.name), "%s", control->name);
	int found = ioctl(fd, SNDRV_CTL_IOCTL_ELEM_INFO, &element);
	if (found != 0 && errno == ENOENT && control->software &&
	    add_software_volume(fd, card, control->name))
		found = ioctl(fd, SNDRV_CTL_IOCTL_ELEM_INFO, &element);
	if (found != 0 || element.type != SNDRV_CTL_ELEM_TYPE_INTEGER || element.count < 1 ||
	    element.count > 128) {
		say("card %d has no integer control %s", card, control->name);
		return false;
	}
	long min = element.value.integer.min;
	long cap = control->cap < element.value.integer.max ? control->cap : element.value.integer.max;
	if (cap <= min)
		return false;
	long step_cdb = 0;
	if (element.access & SNDRV_CTL_ELEM_ACCESS_TLV_READ) {
		unsigned int buffer[2 + 32];
		struct snd_ctl_tlv *tlv = (struct snd_ctl_tlv *)buffer;
		memset(buffer, 0, sizeof(buffer));
		tlv->numid = element.id.numid;
		tlv->length = sizeof(buffer) - sizeof(*tlv);
		if (ioctl(fd, SNDRV_CTL_IOCTL_TLV_READ, tlv) == 0) {
			unsigned int type = tlv->tlv[0];
			if (type == 1)          /* SNDRV_CTL_TLVT_DB_SCALE */
				step_cdb = tlv->tlv[3] & 0xffff;
			else if ((type == 4 || type == 5) && element.value.integer.max > min)
				step_cdb = ((long)(int)tlv->tlv[3] - (long)(int)tlv->tlv[2]) /
					   (element.value.integer.max - min);
		}
	}
	struct snd_ctl_elem_value value;
	memset(&value, 0, sizeof(value));
	value.id = element.id;
	if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_READ, &value) != 0)
		return false;
	long floor = volume_floor(min, cap, step_cdb);
	int percent = volume_step(volume_percent(value.value.integer.value[0], min, floor, cap), steps);
	long raw = volume_raw(percent, min, floor, cap);
	for (unsigned int i = 0; i < element.count; i++)
		value.value.integer.value[i] = raw;
	if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_WRITE, &value) < 0) {
		say("cannot set %s: %s", control->name, strerror(errno));
		return false;
	}
	say("card %d %s: %ld (%d %%)", card, control->name, raw, percent);
	return true;
}

/* One step of the board's playback volume on every card the table names:
 * the card's hardware volume where it has one, else its software volume. */
static void volume(int steps)
{
	FILE *table = fopen(SPEAKER_TABLE, "re");
	if (!table) {
		say("no %s", SPEAKER_TABLE);
		return;
	}
	bool changed = false;
	for (int card = 0; card < 32; card++) {
		char path[32];
		snprintf(path, sizeof(path), "/dev/snd/controlC%d", card);
		int fd = open(path, O_RDWR | O_CLOEXEC);
		if (fd < 0)
			continue;
		struct snd_ctl_card_info info;
		memset(&info, 0, sizeof(info));
		if (ioctl(fd, SNDRV_CTL_IOCTL_CARD_INFO, &info) != 0) {
			close(fd);
			continue;
		}
		/* Hardware first; the software volume only where none changed. */
		bool done = false;
		for (int software = 0; software < 2 && !done; software++) {
			char line[512];
			rewind(table);
			while (fgets(line, sizeof(line), table)) {
				struct speaker_control control;
				if (!speaker_line(line, (const char *)info.driver, (const char *)info.longname, &control) ||
				    control.software != (software == 1))
					continue;
				if (step_control(fd, card, &control, steps))
					done = changed = true;
			}
		}
		close(fd);
	}
	fclose(table);
	if (!changed)
		say("no speaker volume control");
}

/* A device with any of the buttons: gpio-keys, the SMC's, a keyboard. */
static const int watched[] = { CODE_POWER, CODE_HOMEPAGE, CODE_HOME, CODE_VOLUMEUP, CODE_VOLUMEDOWN };

static bool reports_buttons(int fd)
{
	unsigned long bits[KEY_MAX / (8 * sizeof(unsigned long)) + 1];
	memset(bits, 0, sizeof(bits));
	if (ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(bits)), bits) < 0)
		return false;
	for (size_t i = 0; i < sizeof(watched) / sizeof(watched[0]); i++) {
		size_t word = (size_t)watched[i] / (8 * sizeof(unsigned long));
		if (bits[word] >> (watched[i] % (8 * sizeof(unsigned long))) & 1UL)
			return true;
	}
	return false;
}

static void scan_inputs(void)
{
	DIR *dir = opendir(INPUT_DIR);
	if (!dir)
		return;
	struct dirent *entry;
	while ((entry = readdir(dir)) && input_count < MAX_INPUTS) {
		if (strncmp(entry->d_name, "event", 5) != 0 || strlen(entry->d_name) >= sizeof(inputs[0].name))
			continue;
		bool known = false;
		for (int i = 0; i < input_count; i++)
			known |= strcmp(inputs[i].name, entry->d_name) == 0;
		if (known)
			continue;
		char path[PATH_MAX];
		snprintf(path, sizeof(path), INPUT_DIR "/%s", entry->d_name);
		int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
		if (fd < 0)
			continue;
		if (!reports_buttons(fd)) {
			close(fd);
			continue;
		}
		char name[128] = "";
		(void)ioctl(fd, EVIOCGNAME(sizeof(name) - 1), name);
		say("buttons: %s (%s)", path, name);
		inputs[input_count].fd = fd;
		memcpy(inputs[input_count].name, entry->d_name, strlen(entry->d_name) + 1);  /* shorter: checked above */
		input_count++;
	}
	closedir(dir);
}

static void drop_input(int index)
{
	close(inputs[index].fd);
	inputs[index] = inputs[--input_count];
}

static void act(enum action action)
{
	if (action == ACT_NONE)
		return;
	if (desktop_owns_buttons())
		return;
	switch (action) {
	case ACT_SLEEP:
		lock_sessions();   /* asked first: the lock never waits for the screen */
		screen(false);
		break;
	case ACT_WAKE:
		screen(true);
		break;
	case ACT_VOLUME_UP:
		volume(1);
		break;
	case ACT_VOLUME_DOWN:
		volume(-1);
		break;
	case ACT_KEYBOARD:
		toggle_keyboard();
		break;
	default:
		break;
	}
}

static void stop(int signal_number)
{
	(void)signal_number;
	stopping = 1;
}

static int run(void)
{
	/* loginctl's exit is of no interest: the kernel reaps it. */
	signal(SIGCHLD, SIG_IGN);
	struct sigaction stop_action;
	memset(&stop_action, 0, sizeof(stop_action));
	stop_action.sa_handler = stop;
	sigaction(SIGTERM, &stop_action, NULL);
	sigaction(SIGINT, &stop_action, NULL);
	setvbuf(stderr, NULL, _IOLBF, 0);

	int watch = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
	if (watch >= 0 && inotify_add_watch(watch, INPUT_DIR, IN_CREATE | IN_ATTRIB) < 0) {
		close(watch);
		watch = -1;
	}
	lit = !screen_dark();
	scan_inputs();
	if (!input_count)
		say("no buttons yet; waiting for them");

	while (!stopping) {
		struct pollfd fds[MAX_INPUTS + 1];
		int polled = input_count, count = input_count;
		for (int i = 0; i < polled; i++)
			fds[i] = (struct pollfd){ .fd = inputs[i].fd, .events = POLLIN };
		if (watch >= 0)
			fds[count++] = (struct pollfd){ .fd = watch, .events = POLLIN };
		int ready = poll(fds, (nfds_t)count, watch >= 0 ? -1 : 5000);
		if (ready < 0) {
			if (errno == EINTR)
				continue;
			say("poll: %s", strerror(errno));
			return 1;
		}
		/* From the last: a dropped device takes the place of one already read. */
		for (int i = polled - 1; i >= 0; i--) {
			if (!fds[i].revents)
				continue;
			struct raw_event events[64];
			ssize_t n = read(inputs[i].fd, events, sizeof(events));
			if (n < 0 && (errno == EAGAIN || errno == EINTR))
				continue;
			if (n <= 0) {
				say("buttons: %s gone", inputs[i].name);
				drop_input(i);
				continue;
			}
			for (size_t j = 0; j < (size_t)n / sizeof(events[0]); j++) {
				if (events[j].type != CODE_EV_KEY)
					continue;
				int code = events[j].code, value = events[j].value;
				bool other = code == CODE_VOLUMEUP ? volume_down_held : volume_up_held;
				act(decide(code, value, lit));
				if (keyboard_chord(code, value, other))
					act(ACT_KEYBOARD);
				if (code == CODE_VOLUMEUP)
					volume_up_held = value != 0;
				else if (code == CODE_VOLUMEDOWN)
					volume_down_held = value != 0;
			}
		}
		if (watch >= 0 && fds[count - 1].revents) {
			char buffer[4096];
			while (read(watch, buffer, sizeof(buffer)) > 0)
				;
			scan_inputs();
		} else if (watch < 0) {
			scan_inputs();
		}
	}
	/* Never leave a dark screen behind. */
	if (!lit)
		screen(true);
	return 0;
}

#endif

int main(int argc, char **argv)
{
	if (argc == 2 && strcmp(argv[1], "--test") == 0)
		return run_tests();
	if (argc != 1) {
		fprintf(stderr, "usage: orchard-buttons [--test]\n");
		return 2;
	}
#ifdef __linux__
	return run();
#else
	fprintf(stderr, "orchard-buttons runs on Linux\n");
	return 1;
#endif
}
