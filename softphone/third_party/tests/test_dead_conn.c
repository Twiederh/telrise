/* Wählen nach dem Ruhezustand: iOS hat die Verbindung der Anmeldung gekappt, baresip weiß nichts davon.
   argv: eigene IP, Port der Gegenstelle (dead_conn_server.py, schließt ihre Seite absichtlich nie). */
#include <arpa/inet.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <unistd.h>
#include "telrisesip.h"
static volatile int reg = 0, ringing = 0, closed = 0;
static void eh(int ev, const char *c, const char *peer, const char *text, void *arg) {
  (void)c; (void)peer; (void)arg;
  if (ev == TELRISESIP_REGISTER_OK) reg++;
  if (ev == TELRISESIP_CALL_RINGING) ringing = 1;
  if (ev == TELRISESIP_CALL_CLOSED) { closed = 1; printf("beendet: %s\n", text ? text : "-"); }
}
static void wait_for(volatile int *v, int ms) { for (int i = 0; i < ms / 50 && !*v; i++) usleep(50000); }
int main(int argc, char **argv) {
  (void)argc; setvbuf(stdout, NULL, _IONBF, 0); alarm(20);
  char cfg[512], aor[256], cid[256] = ""; int port = atoi(argv[2]), n = 0;
  snprintf(cfg, sizeof cfg, "sip_listen %s:15180\nsip_transports tcp\nrtp_ports 30000-30999\n", argv[1]);
  if (telrisesip_start("Telrise Softphone/test", cfg, "g711", eh, NULL)) return 1;
  snprintf(aor, sizeof aor, "<sip:21@anlage.test>;outbound=\"sip:%s:%d;transport=tcp\";regint=600", argv[1], port);
  printf("Konto %d\n", telrisesip_set_account(aor, NULL, NULL, NULL));
  wait_for(&reg, 5000); printf("angemeldet %d\n", reg);
  for (int fd = 3; fd < 256; fd++) {
    struct sockaddr_in sa; socklen_t l = sizeof sa;
    if (!getpeername(fd, (struct sockaddr *)&sa, &l) && sa.sin_family == AF_INET && ntohs(sa.sin_port) == port)
      n += !shutdown(fd, SHUT_WR);          /* Senden scheitert ab jetzt mit EPIPE, gemeldet wird nichts */
  }
  printf("gekappt %d\n", n);
  printf("Wahl %d\n", telrisesip_dial("sip:21@anlage.test", NULL, NULL, false, cid, sizeof cid));
  wait_for(&ringing, 4000);
  printf("klingelt %d, beendet %d, Anmeldungen %d\n", ringing, closed, reg);
  telrisesip_stop(); return 0;
}
