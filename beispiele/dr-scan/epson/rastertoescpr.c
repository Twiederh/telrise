/* Druckfilter für Epson-Tintendrucker (ESC/P-R), z. B. ET-2870: CUPS-Raster von stdin, Druckbefehle nach stdout.
 * Eigener Code; Befehlsfolge wie bei Epsons offenem Linux-Treiber epson-inkjet-printer-escpr.
 * Print filter for Epson inkjets (ESC/P-R), e.g. ET-2870: CUPS raster on stdin, printer commands on stdout.
 *
 * Die Druckerbeschreibung (ET-2870.ppd) gibt die Einstellungen im Seitenkopf mit:
 * cupsMediaType Papiersorte, cupsInteger0 randlos, cupsInteger1 Qualität 0–2, cupsInteger2/3/4 Helligkeit, Kontrast, Sättigung + 100. */
#include <cups/raster.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { unsigned char *d; size_t n, platz; } Puffer;
static volatile sig_atomic_t abbruch;
static void beenden(int s) { (void)s; abbruch = 1; }

static void dazu(Puffer *p, const void *d, size_t n) {
    if (p->n + n > p->platz) {
        p->platz = (p->n + n) * 2 + 65536;
        if (!(p->d = realloc(p->d, p->platz))) { fputs("ERROR: Zu wenig Speicher\n", stderr); exit(1); }
    }
    memcpy(p->d + p->n, d, n); p->n += n;
}
static void zahl(unsigned char *z, long v, int n) { for (int i = 0; i < n; i++) z[i] = (unsigned char)(v >> (8 * (n - 1 - i))); }

/* ESC, Klasse, Länge (klein zuerst), Name, Werte */
static void befehl(Puffer *p, char klasse, const char *name, const void *werte, size_t n) {
    unsigned char k[10] = {0x1b, klasse, n & 255, n >> 8 & 255, n >> 16 & 255, n >> 24 & 255, name[0], name[1], name[2], name[3]};
    dazu(p, k, 10); if (n) dazu(p, werte, n);
}
#define FEST(p, s) dazu(p, s, sizeof(s) - 1)
#define FERNSTEUERUNG "\x1b(R\x08\0\0REMOTE1"
#define FERNSTEUERUNG_AUS "\x1b\0\0\0"

typedef struct { long papierB, papierH, oben, links, breite, hoehe; int randlos; } Lage;

static Lage lage(const cups_page_header2_t *k) {
    Lage l; double f = k->HWResolution[0] / 72.0;
    double pb = k->cupsPageSize[0] > 0 ? k->cupsPageSize[0] : k->PageSize[0], ph = k->cupsPageSize[1] > 0 ? k->cupsPageSize[1] : k->PageSize[1];
    l.papierB = lround(pb * f); l.papierH = lround(ph * f); l.randlos = k->cupsInteger[0] == 1;
    if (l.randlos) {                                   /* etwas über den Rand hinaus, damit nirgends ein weißer Streifen bleibt */
        l.links = -36; l.oben = -42; l.breite = l.papierB + 72; l.hoehe = l.papierH + 112;
    } else {
        l.links = l.oben = 42;                         /* 3 mm */
        l.breite = l.papierB - 84; l.hoehe = l.papierH - 84;
    }
    return l;
}

static void anfang(Puffer *p, const cups_page_header2_t *k, const Lage *l) {
    FEST(p, "\0\0\0\x1b\x01@EJL 1284.4\n@EJL     \n" "\x1b@" FERNSTEUERUNG
            "JS\x04\0\0\0\0\0" "JH\x0e\0\0\0\0\0\0\0" "ESCPRLib" "HD\x03\0\0\x03\x04" "PP\x03\0\0\x01\xff" "US\x03\0\0\x05\0" "US\x03\0\0\x08\0"
            FERNSTEUERUNG_AUS "\x1b(R\x06\0\0" "ESCPR");
    unsigned char q[9] = {0};
    q[0] = k->cupsMediaType; q[1] = k->cupsInteger[1] > 2 ? 1 : k->cupsInteger[1]; q[2] = k->cupsNumColors == 1;
    for (int i = 0; i < 3; i++) { int w = (int)k->cupsInteger[2 + i]; q[3 + i] = w < 50 || w > 150 ? 0 : (unsigned char)(w - 100); }
    befehl(p, 'q', "setq", q, 9);
    unsigned char n[10] = {0}; befehl(p, 'q', "seti", n, 10);
    unsigned char j[22] = {0};
    zahl(j, l->papierB, 4); zahl(j + 4, l->papierH, 4); zahl(j + 8, l->oben, 2); zahl(j + 10, l->links, 2); zahl(j + 12, l->breite, 4); zahl(j + 16, l->hoehe, 4);
    befehl(p, 'j', "setj", j, 22);
}

/* PackBits über ganze Bildpunkte (3 Byte); liefert 0, wenn es nicht kleiner würde */
static size_t packen(const unsigned char *q, long punkte, unsigned char *z) {
    size_t n = 0, grenze = (size_t)punkte * 3;
    for (long i = 0; i < punkte;) {
        long g = 1;
        while (i + g < punkte && g < 129 && !memcmp(q + i * 3, q + (i + g) * 3, 3)) g++;
        if (g > 1) {
            if (n + 4 > grenze) return 0;
            z[n++] = (unsigned char)(257 - g); memcpy(z + n, q + i * 3, 3); n += 3; i += g;
        } else {
            while (i + g < punkte && g < 128 && !(i + g + 1 < punkte && !memcmp(q + (i + g) * 3, q + (i + g + 1) * 3, 3))) g++;
            if (n + 1 + g * 3 > grenze) return 0;
            z[n++] = (unsigned char)(g - 1); memcpy(z + n, q + i * 3, g * 3); n += g * 3; i += g;
        }
    }
    return n;
}

static void zeile(Puffer *p, long y, const unsigned char *rgb, long breite, unsigned char *hilf) {
    if (rgb[0] == 255 && !memcmp(rgb, rgb + 1, (size_t)breite * 3 - 1)) return;      /* weiße Zeilen kann der Drucker überspringen */
    size_t n = packen(rgb, breite, hilf + 7); int gepackt = n > 0;
    if (!gepackt) { n = (size_t)breite * 3; memcpy(hilf + 7, rgb, n); }
    zahl(hilf, 0, 2); zahl(hilf + 2, y, 2); hilf[4] = gepackt; zahl(hilf + 5, (long)n, 2);
    befehl(p, 'd', "dsnd", hilf, n + 7);
}

/* Eine Rasterzeile auf RGB und die Zielbreite bringen */
static void umsetzen(const unsigned char *q, long qb, int farben, unsigned char *z, long zb, int dehnen) {
    for (long x = 0; x < zb; x++) for (int c = 0; c < 3; c++) {
        int f = farben == 1 ? 0 : c;
        if (dehnen) {
            double s = (x + 0.5) * qb / zb - 0.5; if (s < 0) s = 0; if (s > qb - 1) s = qb - 1;
            long a = (long)s, b = a + 1 < qb ? a + 1 : a; double t = s - a;
            z[x * 3 + c] = (unsigned char)(q[a * farben + f] * (1 - t) + q[b * farben + f] * t + 0.5);
        } else z[x * 3 + c] = x < qb ? q[x * farben + f] : 255;
    }
}

static int seite(cups_raster_t *r, const cups_page_header2_t *k, const Lage *l, Puffer *p) {
    int farben = k->cupsNumColors == 1 ? 1 : 3; long qh = k->cupsHeight;
    unsigned char *q = malloc(k->cupsBytesPerLine), *a = malloc(l->breite * 3), *b = malloc(l->breite * 3), *m = malloc(l->breite * 3), *hilf = malloc(l->breite * 3 + 16);
    if (!q || !a || !b || !m || !hilf) return 0;
    memset(a, 255, l->breite * 3); memset(b, 255, l->breite * 3);
    long gelesen = 0; int ok = 1;                      /* b = zuletzt gelesene Zeile, a = die davor */
    #define LESEN() do { unsigned char *t = a; a = b; b = t; if (cupsRasterReadPixels(r, q, k->cupsBytesPerLine) != k->cupsBytesPerLine) { ok = 0; memset(b, 255, l->breite * 3); } \
                         else umsetzen(q, k->cupsWidth, farben, b, l->breite, l->randlos); gelesen++; } while (0)
    for (long y = 0; y < l->hoehe && ok && !abbruch; y++) {
        if (!l->randlos) {
            if (y >= qh) break;
            LESEN(); if (!ok) break;
            zeile(p, y, b, l->breite, hilf);
        } else {
            double s = (y + 0.5) * qh / l->hoehe - 0.5; if (s < 0) s = 0; if (s > qh - 1) s = qh - 1;
            long u = (long)s, o = u + 1 < qh ? u + 1 : u; double t = s - u;
            while (gelesen <= o && ok) LESEN();
            if (!ok) break;
            const unsigned char *u1 = gelesen - 1 == u ? b : a;
            for (long i = 0; i < l->breite * 3; i++) m[i] = (unsigned char)(u1[i] * (1 - t) + b[i] * t + 0.5);
            zeile(p, y, m, l->breite, hilf);
        }
    }
    while (ok && !abbruch && gelesen < qh) LESEN();     /* Rest, damit der nächste Seitenkopf stimmt */
    free(q); free(a); free(b); free(m); free(hilf);
    return ok;
}

static void ausgeben(const Puffer *p) { if (p->n) fwrite(p->d, 1, p->n, stdout); }

/* rest: wie viele Seiten noch folgen, höchstens 2 */
static void seite_ausgeben(Puffer *s, int rest) {
    Puffer p = {0}; unsigned char r = (unsigned char)rest, null = 0;
    befehl(&p, 'p', "sttp", NULL, 0); befehl(&p, 'p', "setn", &r, 1); ausgeben(&p); ausgeben(s);
    p.n = 0; befehl(&p, 'p', "endp", &null, 1); ausgeben(&p); fflush(stdout);
    free(p.d); free(s->d); memset(s, 0, sizeof *s);
}

int main(int argc, char **argv) {
    (void)argc; (void)argv;
    signal(SIGPIPE, SIG_IGN); signal(SIGTERM, beenden);
    cups_raster_t *r = cupsRasterOpen(0, CUPS_RASTER_READ);
    if (!r) { fputs("ERROR: Kein Rasterbild\n", stderr); return 1; }
    cups_page_header2_t k; Lage l = {0}; Puffer warten[2] = {{0}}, p = {0}; int zahl_wartend = 0, seiten = 0, fehler = 0;
    while (!abbruch && !fehler && cupsRasterReadHeader2(r, &k)) {
        if (k.cupsBitsPerColor != 8 || k.cupsColorOrder != CUPS_ORDER_CHUNKED || (k.cupsNumColors != 1 && k.cupsNumColors != 3) || !k.cupsWidth || !k.cupsHeight || k.HWResolution[0] != 360) {
            fputs("ERROR: Rasterformat nicht unterstützt\n", stderr); fehler = 1; break;
        }
        if (!seiten) {
            l = lage(&k);
            if (l.breite < 100 || l.hoehe < 100 || l.breite > 10000 || l.hoehe > 32000) { fputs("ERROR: Papiergröße nicht unterstützt\n", stderr); fehler = 1; break; }
            anfang(&p, &k, &l); ausgeben(&p);
        }
        fprintf(stderr, "PAGE: %d 1\n", ++seiten);
        if (zahl_wartend == 2) { seite_ausgeben(&warten[0], 2); warten[0] = warten[1]; memset(&warten[1], 0, sizeof(Puffer)); zahl_wartend = 1; }
        if (!seite(r, &k, &l, &warten[zahl_wartend])) { if (!abbruch) fputs("ERROR: Druckdaten unvollständig\n", stderr); fehler = 1; }
        zahl_wartend++;
    }
    for (int i = 0; i < zahl_wartend; i++) seite_ausgeben(&warten[i], zahl_wartend - 1 - i);
    if (seiten) {
        p.n = 0; befehl(&p, 'j', "endj", NULL, 0);
        FEST(&p, "\x1b@" FERNSTEUERUNG "JE\x01\0\0" FERNSTEUERUNG_AUS); ausgeben(&p); fflush(stdout);
    } else if (!fehler && !abbruch) { fputs("ERROR: Keine Seiten\n", stderr); fehler = 1; }
    cupsRasterClose(r);
    return fehler || ferror(stdout);
}
