/* Equaliser and limiter for the small speaker, as a LADSPA plugin so ALSA can run it (see asoundrc).
 * Reads eq.txt next to the plugin each time a sound starts, so it can be changed without building:
 *     gain DB | hp HZ Q | peak HZ DB Q | high HZ DB Q | low HZ DB Q | limit DB | release S | bass HZ DB Q LIMIT
 * release S: how fast the limiter lets go, 0.15 s unless given. Short makes a voice louder.
 * bass is a peak whose added part never gets louder than LIMIT: full boost when quiet, less when loud.
 * Build:  gcc -O2 -shared -fPIC -o jarvis_eq.so jarvis_eq.c -lm
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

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

#define MAX 16
typedef struct { double b0, b1, b2, a1, a2, z1, z2; } Biquad;
typedef struct { Data *in, *out; Biquad f[MAX], band; int n; double gain, limit, env, release, bass, bass_limit, bass_env; } Eq;

static double step(Biquad *q, double x)
{
    double y = q->b0 * x + q->z1;
    q->z1 = q->b1 * x - q->a1 * y + q->z2 + 1e-20;                     /* the tiny number keeps silence cheap */
    q->z2 = q->b2 * x - q->a2 * y;
    return y;
}

/* x, held at the limit when it is louder than that, back up in 0.15 s */
static double hold(double x, double limit, double *env, double release)
{
    double level = fabs(x);
    *env = level > *env ? level : level + release * (*env - level);
    return *env > limit ? x * limit / *env : x;
}

static void biquad(Biquad *q, const char *kind, double hz, double db, double Q, double rate)
{
    double A = pow(10, db / 40), w = 2 * M_PI * hz / rate, c = cos(w), al = sin(w) / (2 * Q), s = 2 * sqrt(A) * al, a0;
    if (!strcmp(kind, "hp")) {
        a0 = 1 + al;
        *q = (Biquad){ (1 + c) / 2, -(1 + c), (1 + c) / 2, -2 * c, 1 - al, 0, 0 };
    } else if (!strcmp(kind, "bass")) {
        a0 = 1 + al;
        *q = (Biquad){ al, 0, -al, -2 * c, 1 - al, 0, 0 };
    } else if (!strcmp(kind, "peak")) {
        a0 = 1 + al / A;
        *q = (Biquad){ 1 + al * A, -2 * c, 1 - al * A, -2 * c, 1 - al / A, 0, 0 };
    } else {
        double k = !strcmp(kind, "high") ? 1 : -1;                    /* a low shelf is a high shelf mirrored */
        a0 = (A + 1) - k * (A - 1) * c + s;
        *q = (Biquad){ A * ((A + 1) + k * (A - 1) * c + s), -2 * k * A * ((A - 1) + k * (A + 1) * c),
                       A * ((A + 1) + k * (A - 1) * c - s), 2 * k * ((A - 1) - k * (A + 1) * c),
                       (A + 1) - k * (A - 1) * c - s, 0, 0 };
    }
    q->b0 /= a0; q->b1 /= a0; q->b2 /= a0; q->a1 /= a0; q->a2 /= a0;
}

static Handle make(const Descriptor *d, unsigned long rate)
{
    (void)d;
    Eq *e = calloc(1, sizeof *e);
    Dl_info here;
    char path[4096] = "", line[256], kind[16], *slash;
    if (!e) return NULL;
    e->gain = 1; e->limit = 0.98; e->release = exp(-1.0 / (0.15 * rate));
    if (dladdr((void *)make, &here)) snprintf(path, sizeof path - 8, "%s", here.dli_fname);
    strcpy((slash = strrchr(path, '/')) ? slash + 1 : path, "eq.txt");
    FILE *f = fopen(path, "r");
    while (f && fgets(line, sizeof line, f)) {
        double a = 0, b = 0, c = 0, d2 = 0;
        int n = sscanf(line, "%15s %lf %lf %lf %lf", kind, &a, &b, &c, &d2);
        if (n < 2 || kind[0] == '#') continue;
        if (!strcmp(kind, "gain")) e->gain = pow(10, a / 20);
        else if (!strcmp(kind, "limit")) e->limit = pow(10, a / 20);
        else if (!strcmp(kind, "release") && a > 0) e->release = exp(-1 / (a * rate));
        else if (e->n == MAX || a < 10 || a > rate * 0.45) continue;
        else if (!strcmp(kind, "bass") && n == 5 && c > 0) {
            biquad(&e->band, kind, a, 0, c, rate);
            e->bass = pow(10, b / 20) - 1; e->bass_limit = pow(10, d2 / 20);
        } else if (!strcmp(kind, "hp") && n >= 3 && b > 0) biquad(&e->f[e->n++], kind, a, 0, b, rate);
        else if ((!strcmp(kind, "peak") || !strcmp(kind, "high") || !strcmp(kind, "low")) && n == 4 && c > 0)
            biquad(&e->f[e->n++], kind, a, b, c, rate);
    }
    if (f) fclose(f);
    return e;
}

static void port(Handle h, unsigned long i, Data *p) { if (i) ((Eq *)h)->out = p; else ((Eq *)h)->in = p; }

static void run(Handle h, unsigned long n)
{
    Eq *e = h;
    for (unsigned long i = 0; i < n; i++) {
        double x = e->in[i] * e->gain;
        for (int k = 0; k < e->n; k++) x = step(&e->f[k], x);
        if (e->bass) x += hold(e->bass * step(&e->band, x), e->bass_limit, &e->bass_env, e->release);
        e->out[i] = hold(x, e->limit, &e->env, e->release);
    }
}

static const int ports[] = { 1 | 8, 2 | 8 };                          /* audio in, audio out */
static const char *const names[] = { "in", "out" };
static const RangeHint hints[2];
static const Descriptor eq = { 4242, "jarvis_eq", 0, "Jarvis speaker equaliser", "vLX42", "MIT", 2, ports, names, hints, NULL,
                               make, port, NULL, run, NULL, NULL, NULL, free };

const Descriptor *ladspa_descriptor(unsigned long i) { return i ? NULL : &eq; }
