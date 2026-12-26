/* Lets Jarvis hear what is being played, so he can take it out of what the microphones pick up. A LADSPA plugin that
 * passes stereo sound through untouched and leaves a copy of the last 12 seconds in /dev/shm/jarvis_music. It never
 * waits for a reader, so the music does not depend on Jarvis running.
 *     file: u64 frames written so far | u32 sample rate | u32 frames in the ring | ring of int16 left, right
 * Build:  gcc -O2 -shared -fPIC -o jarvis_tap.so jarvis_tap.c
 */
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

/* the part of ladspa.h that is needed, so the header package is not */
typedef float Data;
typedef void *Handle;
typedef struct { int hints; Data lower, upper; } RangeHint;
typedef struct Descriptor {
    unsigned long UniqueID; const char *Label; int Properties; const char *Name, *Maker, *Copyright;
    unsigned long PortCount; const int *PortDescriptors; const char *const *PortNames; const RangeHint *PortRangeHints;
    void *ImplementationData;
    Handle (*instantiate)(const struct Descriptor *, unsigned long);
    void (*connect_port)(Handle, unsigned long, Data *);
    void (*activate)(Handle);
    void (*run)(Handle, unsigned long);
    void (*run_adding)(Handle, unsigned long);
    void (*set_run_adding_gain)(Handle, Data);
    void (*deactivate)(Handle);
    void (*cleanup)(Handle);
} Descriptor;

#define RING (1u << 19)
typedef struct { uint64_t written; uint32_t rate, frames; int16_t s[RING][2]; } Shared;
typedef struct { Data *port[4]; Shared *m; } Tap;

static Handle make(const Descriptor *d, unsigned long rate)
{
    (void)d;
    Tap *t = calloc(1, sizeof *t);
    if (!t) return NULL;
    int fd = open("/dev/shm/jarvis_music", O_RDWR | O_CREAT | O_NOFOLLOW, 0600);
    if (fd >= 0) {
        void *p = ftruncate(fd, sizeof(Shared)) ? MAP_FAILED : mmap(NULL, sizeof(Shared), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        close(fd);
        if (p != MAP_FAILED) { t->m = p; t->m->rate = rate; t->m->frames = RING; }
    }
    return t;                                                          /* without the file the music still plays */
}

static int16_t whole(Data x) { x *= 32767; return x > 32767 ? 32767 : x < -32768 ? -32768 : (int16_t)x; }

static void run(Handle h, unsigned long n)
{
    Tap *t = h;
    if (t->m) {
        uint64_t w = t->m->written;
        for (unsigned long i = 0; i < n; i++)
            for (int c = 0; c < 2; c++) t->m->s[(w + i) % RING][c] = whole(t->port[c][i]);
        __atomic_store_n(&t->m->written, w + n, __ATOMIC_RELEASE);
    }
    for (int c = 0; c < 2; c++)
        if (t->port[c] != t->port[c + 2]) memmove(t->port[c + 2], t->port[c], n * sizeof(Data));
}

static void port(Handle h, unsigned long i, Data *p) { if (i < 4) ((Tap *)h)->port[i] = p; }
static void end(Handle h) { Tap *t = h; if (t->m) munmap(t->m, sizeof(Shared)); free(t); }

static const int ports[] = { 1 | 8, 1 | 8, 2 | 8, 2 | 8 };             /* audio in, audio out */
static const char *const names[] = { "in left", "in right", "out left", "out right" };
static const RangeHint hints[4];
static const Descriptor tap = { 4243, "jarvis_tap", 0, "Copy of the music for Jarvis", "vLX42", "MIT", 4, ports, names, hints,
                                NULL, make, port, NULL, run, NULL, NULL, NULL, end };

const Descriptor *ladspa_descriptor(unsigned long i) { return i ? NULL : &tap; }
