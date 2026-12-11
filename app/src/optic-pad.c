/* optic-pad: the CardputerZero keyboard as a game controller, for PortMaster ports.
 *
 *   optic-pad [--keyboard] [--map FILE] -- COMMAND [ARGS...]
 *
 * Runs COMMAND with a virtual Xbox 360 pad (uinput) made from the keyboard, so ports find a
 * controller they already know (SDL's gamecontrollerdb has it). The keyboard is grabbed while the
 * game runs, so the game only sees the pad; --keyboard leaves the keyboard visible too, for ports
 * that are played with keys.
 *
 * Default layout (letters only):
 *     W A S D = d-pad (and the left stick)     J K U I = A B X Y   (Space = A too)
 *     Q / E = LB / RB, Z / C = LT / RT, Enter = Start, Backspace = Select, Tab / L = stick presses,
 *     tap ESC = Guide.  Hold ESC 2 s = quit the game.  fn+S / fn+D / fn+A = volume, as everywhere.
 *
 * A real controller (Bluetooth or USB) is used as it is: the game reads it directly. If one is
 * connected when the game starts, the keyboard pad is only made once a game key is pressed, so the
 * real controller is player 1. On a real controller, hold the Xbox / Guide button 2 s (or View +
 * Menu together 2 s) to quit the game, like holding ESC.
 * Whichever was used last, keys or a controller, is written to $XDG_RUNTIME_DIR/optic-input-mode
 * ("keys" or "pad"), so PortMaster (patched by optic-pm-play) shows the matching button hints.
 * --map FILE: lines "KEYCODE TARGET" (evdev code number, target name as in the table below) add to
 * or replace the defaults; "KEYCODE none" drops a key.
 *
 * Needs read access to the keyboard (group input) and write access to /dev/uinput (the package's
 * udev rule gives group input 0660). Build: cc -O2 -Wall -o optic-pad optic-pad.c
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <linux/uinput.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

enum Target {
    T_NONE, T_UP, T_DOWN, T_LEFT, T_RIGHT, T_A, T_B, T_X, T_Y, T_LB, T_RB, T_LT, T_RT,
    T_START, T_SELECT, T_GUIDE, T_L3, T_R3, T_COUNT
};
static const char *tnames[T_COUNT] = {"none", "up", "down", "left", "right", "a", "b", "x", "y",
                                      "lb", "rb", "lt", "rt", "start", "select", "guide", "l3", "r3"};
static const int tbtn[T_COUNT] = {0, 0, 0, 0, 0, BTN_SOUTH, BTN_EAST, BTN_WEST, BTN_NORTH, BTN_TL,
                                  BTN_TR, 0, 0, BTN_START, BTN_SELECT, BTN_MODE, BTN_THUMBL, BTN_THUMBR};

#define HASBIT(b, k) ((b)[(k) / (8 * sizeof(unsigned long))] >> ((k) % (8 * sizeof(unsigned long))) & 1)

static int is_real_pad(int fd);
static unsigned char keymap[KEY_MAX + 1];
static int held[T_COUNT];          /* how many keys hold each target */
static int ui = -1;
static int pad_made;               /* the keyboard pad exists (or making it failed: don't retry) */
static pid_t child;
static int quitting;

static long now_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000L + t.tv_nsec / 1000000L;
}

static void emit(int type, int code, int value) {
    struct input_event e;
    memset(&e, 0, sizeof e);
    e.type = type;
    e.code = code;
    e.value = value;
    if (write(ui, &e, sizeof e) < 0) { /* the game goes on without this event */ }
}

static void defaults(void) {
    /* letters only: the CardputerZero's symbol keys need SYM and arrive as its own codes */
    keymap[KEY_W] = T_UP;         keymap[KEY_S] = T_DOWN;
    keymap[KEY_A] = T_LEFT;       keymap[KEY_D] = T_RIGHT;
    keymap[KEY_UP] = T_UP;        keymap[KEY_DOWN] = T_DOWN;
    keymap[KEY_LEFT] = T_LEFT;    keymap[KEY_RIGHT] = T_RIGHT;
    keymap[KEY_J] = T_A;          keymap[KEY_K] = T_B;
    keymap[KEY_U] = T_X;          keymap[KEY_I] = T_Y;
    keymap[KEY_SPACE] = T_A;
    /* F Z X C = the d-pad too, with or without fn, as in the app's own menus (and the fn
     * arrows' plain keys ; , . /) */
    keymap[KEY_F] = T_UP;         keymap[KEY_X] = T_DOWN;
    keymap[KEY_Z] = T_LEFT;       keymap[KEY_C] = T_RIGHT;
    keymap[KEY_SEMICOLON] = T_UP; keymap[KEY_DOT] = T_DOWN;
    keymap[KEY_COMMA] = T_LEFT;   keymap[KEY_SLASH] = T_RIGHT;
    keymap[KEY_Q] = T_LB;         keymap[KEY_E] = T_RB;
    keymap[KEY_V] = T_LT;         keymap[KEY_B] = T_RT;
    keymap[KEY_ENTER] = T_START;  keymap[KEY_KPENTER] = T_START;
    keymap[KEY_BACKSPACE] = T_SELECT;
    keymap[KEY_TAB] = T_L3;       keymap[KEY_L] = T_R3;
}

static void load_map(const char *path) {
    FILE *f = fopen(path, "r");
    if (!f) { fprintf(stderr, "optic-pad: can't read %s\n", path); return; }
    char line[128], name[32];
    int code;
    while (fgets(line, sizeof line, f)) {
        if (line[0] == '#' || sscanf(line, "%d %31s", &code, name) != 2) continue;
        if (code < 0 || code > KEY_MAX) continue;
        for (int t = 0; t < T_COUNT; t++)
            if (!strcmp(name, tnames[t])) keymap[code] = (unsigned char)t;
    }
    fclose(f);
}

static int make_pad(void) {
    int fd = open("/dev/uinput", O_WRONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) { perror("optic-pad: /dev/uinput"); return -1; }
    ioctl(fd, UI_SET_EVBIT, EV_KEY);
    ioctl(fd, UI_SET_EVBIT, EV_ABS);
    for (int t = 0; t < T_COUNT; t++) if (tbtn[t]) ioctl(fd, UI_SET_KEYBIT, tbtn[t]);
    struct uinput_abs_setup a;
    const int axes[] = {ABS_X, ABS_Y, ABS_RX, ABS_RY, ABS_Z, ABS_RZ, ABS_HAT0X, ABS_HAT0Y};
    for (unsigned i = 0; i < sizeof axes / sizeof axes[0]; i++) {
        memset(&a, 0, sizeof a);
        a.code = axes[i];
        if (axes[i] == ABS_HAT0X || axes[i] == ABS_HAT0Y) { a.absinfo.minimum = -1; a.absinfo.maximum = 1; }
        else if (axes[i] == ABS_Z || axes[i] == ABS_RZ) { a.absinfo.minimum = 0; a.absinfo.maximum = 255; }
        else { a.absinfo.minimum = -32768; a.absinfo.maximum = 32767; a.absinfo.flat = 128; a.absinfo.fuzz = 16; }
        ioctl(fd, UI_SET_ABSBIT, axes[i]);
        ioctl(fd, UI_ABS_SETUP, &a);
    }
    struct uinput_setup s;
    memset(&s, 0, sizeof s);
    s.id.bustype = BUS_USB;
    s.id.vendor = 0x045e;    /* Microsoft Xbox 360 pad: every port's mapping knows it */
    s.id.product = 0x028e;
    s.id.version = 0x0114;
    snprintf(s.name, sizeof s.name, "Microsoft X-Box 360 pad");
    ioctl(fd, UI_SET_PHYS, "optic-pad");   /* how our own pad is told apart from a real one */
    if (ioctl(fd, UI_DEV_SETUP, &s) < 0 || ioctl(fd, UI_DEV_CREATE) < 0) {
        perror("optic-pad: create pad");
        close(fd);
        return -1;
    }
    return fd;
}

static void sync_axes(void) {
    const int x = (held[T_RIGHT] > 0) - (held[T_LEFT] > 0);
    const int y = (held[T_DOWN] > 0) - (held[T_UP] > 0);
    emit(EV_ABS, ABS_HAT0X, x);
    emit(EV_ABS, ABS_HAT0Y, y);
    emit(EV_ABS, ABS_X, x * 32767);
    emit(EV_ABS, ABS_Y, y * 32767);
    emit(EV_ABS, ABS_Z, held[T_LT] > 0 ? 255 : 0);
    emit(EV_ABS, ABS_RZ, held[T_RT] > 0 ? 255 : 0);
}

/* made the first time a game key is pressed, when a real controller was there at the start */
static void ensure_pad(void) {
    if (pad_made) return;
    pad_made = 1;
    ui = make_pad();
}

static void press(int t, int down) {
    if (t == T_NONE) return;
    ensure_pad();
    if (ui < 0) return;
    const int before = held[t] > 0;
    held[t] += down ? 1 : -1;
    if (held[t] < 0) held[t] = 0;
    const int after = held[t] > 0;
    if (before == after) return;
    if (tbtn[t]) emit(EV_KEY, tbtn[t], after);
    else sync_axes();
    emit(EV_SYN, SYN_REPORT, 0);
}

/* the keyboards: the CardputerZero keypad and anything else with letter keys (not our own pad) */
static int open_keyboards(int *fds, int max, int grab) {
    int n = 0;
    DIR *d = opendir("/dev/input");
    if (!d) return 0;
    struct dirent *e;
    while ((e = readdir(d)) && n < max) {
        if (strncmp(e->d_name, "event", 5)) continue;
        char p[300];
        snprintf(p, sizeof p, "/dev/input/%s", e->d_name);
        int fd = open(p, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) continue;
        unsigned long bits[KEY_MAX / (8 * sizeof(unsigned long)) + 1];
        memset(bits, 0, sizeof bits);
        char name[256] = "";
        ioctl(fd, EVIOCGNAME(sizeof name), name);
        ioctl(fd, EVIOCGBIT(EV_KEY, sizeof bits), bits);
#define HAS(k) (bits[(k) / (8 * sizeof(unsigned long))] >> ((k) % (8 * sizeof(unsigned long))) & 1)
        char phys[64] = "";
        ioctl(fd, EVIOCGPHYS(sizeof phys), phys);
        /* optic-keys (Optic OS) is a copy of the keypad: reading both would count every key twice */
        if (strncmp(phys, "optic-pad", 9) && strcmp(name, "optic-keys") && !strstr(name, "X-Box") && !is_real_pad(fd) && HAS(KEY_ESC) &&
            (HAS(KEY_A) || HAS(KEY_ENTER))) {
            if (grab) ioctl(fd, EVIOCGRAB, 1);
            fds[n++] = fd;
        } else close(fd);
    }
    closedir(d);
    return n;
}

static int on_path(const char *prog) {
    const char *path = getenv("PATH");
    if (!path) path = "/usr/bin:/bin";
    char dir[512];
    while (*path) {
        size_t n = strcspn(path, ":");
        if (n && n < sizeof dir - 64) {
            snprintf(dir, sizeof dir, "%.*s/%s", (int)n, path, prog);
            if (access(dir, X_OK) == 0) return 1;
        }
        path += n + (path[n] == ':');
    }
    return 0;
}

static void run_quiet(char *const argv[]) {
    pid_t p = fork();
    if (p == 0) {
        int nul = open("/dev/null", O_WRONLY);
        if (nul >= 0) { dup2(nul, 1); dup2(nul, 2); }
        execvp(argv[0], argv);
        _exit(127);
    }
    if (p > 0) waitpid(p, NULL, 0);
}

/* PipeWire (the stock CardputerZero OS) through wpctl; Optic OS has plain ALSA, through `optic volume`. */
static void volume(int code) {
    static int wp = -1, muted_at = -1;
    if (wp < 0) wp = on_path("wpctl");
    if (wp) {
        if (code == KEY_MUTE) {
            char *a[] = {"wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle", NULL};
            run_quiet(a);
        } else {
            char *a[] = {"wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@",
                         code == KEY_VOLUMEUP ? "5%+" : "5%-", NULL};
            run_quiet(a);
        }
        return;
    }
    if (code == KEY_MUTE) {
        /* no mute switch there: remember the level, go to 0, and back on the next press */
        char level[16] = "0";
        if (muted_at >= 0) { snprintf(level, sizeof level, "%d", muted_at); muted_at = -1; }
        else {
            muted_at = 50;
            FILE *f = popen("optic volume 2>/dev/null", "r");
            if (f) {
                char line[96];
                if (fgets(line, sizeof line, f)) {
                    int v;
                    if (sscanf(line, "volume %d", &v) == 1 && v > 0) muted_at = v;
                }
                pclose(f);
            }
        }
        char *a[] = {"optic", "volume", level, NULL};
        run_quiet(a);
        return;
    }
    muted_at = -1;
    char *a[] = {"optic", "volume", code == KEY_VOLUMEUP ? "up" : "down", NULL};
    run_quiet(a);
}

/* ---- real controllers: read alongside the game (never grabbed), for the quit gesture and to
 * know that the controller, not the keys, was used last */

#define MAX_PADS 4
static struct { int fd; char path[64]; long guide_at, both_at; int view, menu; } pads[MAX_PADS];
static int npads;

/* a controller: gamepad buttons and a stick or a d-pad. Not ours, and not Optic OS's optic-keys
 * (a keyboard that declares every key, gamepad buttons included). */
static int is_real_pad(int fd) {
    unsigned long bits[KEY_MAX / (8 * sizeof(unsigned long)) + 1], abs[ABS_MAX / (8 * sizeof(unsigned long)) + 1];
    memset(bits, 0, sizeof bits);
    memset(abs, 0, sizeof abs);
    char phys[64] = "", name[128] = "";
    ioctl(fd, EVIOCGPHYS(sizeof phys), phys);
    ioctl(fd, EVIOCGNAME(sizeof name), name);
    if (!strncmp(phys, "optic-pad", 9) || !strcmp(name, "optic-keys")) return 0;
    if (ioctl(fd, EVIOCGBIT(EV_KEY, sizeof bits), bits) < 0) return 0;
    if (ioctl(fd, EVIOCGBIT(EV_ABS, sizeof abs), abs) < 0) return 0;
    return HASBIT(bits, BTN_SOUTH) && (HASBIT(abs, ABS_X) || HASBIT(abs, ABS_HAT0X));
}

static void scan_pads(void) {
    DIR *d = opendir("/dev/input");
    if (!d) return;
    struct dirent *e;
    while ((e = readdir(d)) && npads < MAX_PADS) {
        if (strncmp(e->d_name, "event", 5)) continue;
        char p[300];
        snprintf(p, sizeof p, "/dev/input/%s", e->d_name);
        if (strlen(p) >= sizeof pads[0].path) continue;
        int known = 0;
        for (int i = 0; i < npads; i++) if (!strcmp(pads[i].path, p)) known = 1;
        if (known) continue;
        int fd = open(p, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) continue;
        if (!is_real_pad(fd)) { close(fd); continue; }
        memset(&pads[npads], 0, sizeof pads[npads]);
        pads[npads].fd = fd;
        snprintf(pads[npads].path, sizeof pads[npads].path, "%s", p);
        npads++;
    }
    closedir(d);
}

static void drop_pad(int i) {
    close(pads[i].fd);
    pads[i] = pads[--npads];
}

/* "keys" or "pad", whichever was used last (only written when it changes) */
static void set_mode(int pad) {
    static int mode = -1;
    if (mode == pad) return;
    mode = pad;
    const char *dir = getenv("XDG_RUNTIME_DIR");
    if (!dir || !*dir) return;
    char path[256], tmp[272];
    snprintf(path, sizeof path, "%s/optic-input-mode", dir);
    snprintf(tmp, sizeof tmp, "%s.%d", path, (int)getpid());
    FILE *f = fopen(tmp, "w");
    if (!f) return;
    fputs(pad ? "pad\n" : "keys\n", f);
    if (fclose(f) == 0) rename(tmp, path);
    else unlink(tmp);
}

/* Asked to stop (the launcher's ESC hold, a shutdown): end the whole game, as holding ESC does.
 * Passing the signal on to cage alone isn't enough: cage then waits for the game, which keeps
 * running, and the keyboard stays ours. */
static volatile sig_atomic_t stop_asked;
static void on_signal(int sig) {
    (void)sig;
    stop_asked = 1;
}

static void end_game(void) {
    if (quitting || child <= 0) return;
    quitting = 1;
    /* the game and anything it started (ports run through shell scripts) */
    kill(-child, SIGTERM);
    kill(child, SIGTERM);
    for (int i = 0; i < 30; i++) {
        if (waitpid(child, NULL, WNOHANG) == child) { child = 0; return; }
        usleep(100000);
    }
    kill(-child, SIGKILL);
    kill(child, SIGKILL);
}

int main(int argc, char **argv) {
    int grab = 1, i = 1;
    defaults();
    for (; i < argc; i++) {
        if (!strcmp(argv[i], "--keyboard")) grab = 0;
        else if (!strcmp(argv[i], "--map") && i + 1 < argc) load_map(argv[++i]);
        else if (!strcmp(argv[i], "--")) { i++; break; }
        else break;
    }
    if (i >= argc) {
        fprintf(stderr, "usage: optic-pad [--keyboard] [--map FILE] -- COMMAND [ARGS...]\n");
        return 2;
    }
    scan_pads();
    if (npads == 0) {
        /* no real controller: the keyboard pad is the controller, made before the game looks */
        pad_made = 1;
        ui = make_pad();
        if (ui < 0) { execvp(argv[i], argv + i); return 127; }   /* no pad: still run the game */
        usleep(200000);   /* let udev and SDL see the new pad before the game looks */
        set_mode(0);
    } else {
        set_mode(1);
    }

    child = fork();
    if (child == 0) {
        setpgid(0, 0);
        if (ui >= 0) close(ui);
        for (int k = 0; k < npads; k++) close(pads[k].fd);
        execvp(argv[i], argv + i);
        perror("optic-pad: exec");
        _exit(127);
    }
    setpgid(child, child);
    signal(SIGTERM, on_signal);
    signal(SIGINT, on_signal);
    signal(SIGHUP, on_signal);

    int kb[8];
    const int nkb = open_keyboards(kb, 8, grab);
    struct pollfd pf[8 + MAX_PADS];
    long esc_at = 0, scanned = now_ms();
    int status = 0;

    for (;;) {
        pid_t w = waitpid(child, &status, WNOHANG);
        if (w == child) break;
        const long t = now_ms();
        if (t - scanned >= 2000) { scan_pads(); scanned = t; }   /* a controller switched on mid-game */
        int held_gesture = esc_at != 0;
        for (int k = 0; k < npads; k++) held_gesture |= pads[k].guide_at || pads[k].both_at;
        for (int k = 0; k < nkb; k++) { pf[k].fd = kb[k]; pf[k].events = POLLIN; pf[k].revents = 0; }
        for (int k = 0; k < npads; k++) { pf[nkb + k].fd = pads[k].fd; pf[nkb + k].events = POLLIN; pf[nkb + k].revents = 0; }
        if (poll(pf, nkb + npads, held_gesture ? 50 : 250) < 0 && errno != EINTR) break;
        const long t2 = now_ms();
        int quit = stop_asked || (esc_at && t2 - esc_at >= 2000);
        for (int k = 0; k < npads; k++)
            if ((pads[k].guide_at && t2 - pads[k].guide_at >= 2000) || (pads[k].both_at && t2 - pads[k].both_at >= 2000)) quit = 1;
        if (quit) { end_game(); break; }
        for (int k = 0; k < nkb; k++) {
            if (!(pf[k].revents & POLLIN)) continue;
            struct input_event ev[32];
            ssize_t r = read(pf[k].fd, ev, sizeof ev);
            for (ssize_t j = 0; j < r / (ssize_t)sizeof ev[0]; j++) {
                if (ev[j].type != EV_KEY || ev[j].value == 2 || ev[j].code > KEY_MAX) continue;
                const int down = ev[j].value != 0;
                if (ev[j].code == KEY_VOLUMEUP || ev[j].code == KEY_VOLUMEDOWN || ev[j].code == KEY_MUTE) {
                    /* the keyboard is ours while a game runs, so the volume keys are handled here */
                    if (down) volume(ev[j].code);
                    continue;
                }
                if (down) set_mode(0);
                if (ev[j].code == KEY_ESC) {
                    if (down) esc_at = now_ms();
                    else if (esc_at) {   /* a tap: Guide */
                        esc_at = 0;
                        /* held 100 ms: a game reading its buttons once a frame would miss a press
                         * and release sent together (RetroArch's menu didn't open) */
                        press(T_GUIDE, 1);
                        usleep(100000);
                        press(T_GUIDE, 0);
                    }
                    continue;
                }
                press(keymap[ev[j].code], down);
            }
        }
        for (int k = npads - 1; k >= 0; k--) {
            const short rev = pf[nkb + k].revents;
            if (rev & (POLLERR | POLLHUP | POLLNVAL)) { drop_pad(k); continue; }   /* switched off */
            if (!(rev & POLLIN)) continue;
            struct input_event ev[32];
            ssize_t r = read(pads[k].fd, ev, sizeof ev);
            if (r < 0 && errno == ENODEV) { drop_pad(k); continue; }
            for (ssize_t j = 0; j < r / (ssize_t)sizeof ev[0]; j++) {
                if (ev[j].type == EV_KEY && ev[j].value != 2) {
                    const int down = ev[j].value != 0;
                    if (down) set_mode(1);
                    if (ev[j].code == BTN_MODE) pads[k].guide_at = down ? now_ms() : 0;
                    if (ev[j].code == BTN_SELECT) pads[k].view = down;
                    if (ev[j].code == BTN_START) pads[k].menu = down;
                    if (ev[j].code == BTN_SELECT || ev[j].code == BTN_START)
                        pads[k].both_at = pads[k].view && pads[k].menu ? (pads[k].both_at ? pads[k].both_at : now_ms()) : 0;
                } else if (ev[j].type == EV_ABS && (ev[j].code == ABS_HAT0X || ev[j].code == ABS_HAT0Y) && ev[j].value) {
                    set_mode(1);
                }
            }
        }
    }
    if (child > 0) waitpid(child, &status, 0);
    for (int k = 0; k < nkb; k++) { ioctl(kb[k], EVIOCGRAB, 0); close(kb[k]); }
    for (int k = 0; k < npads; k++) close(pads[k].fd);
    if (ui >= 0) {
        ioctl(ui, UI_DEV_DESTROY);
        close(ui);
    }
    return WIFEXITED(status) ? WEXITSTATUS(status) : 0;
}
