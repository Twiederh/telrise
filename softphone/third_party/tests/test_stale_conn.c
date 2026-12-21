/* iPhone nach dem Ruhezustand, so wie SIPManager die C-Schicht benutzt.
   argv: eigene IP, Port, "wahl" oder "anmelden", "alt" oder "neu" (mit frischer Verbindung) */
#include <arpa/inet.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>
#include "telrisesip.h"
static volatile int reg = 0, fail = 0, ringing = 0, closed = 0;
static void eh(int ev, const char *c, const char *peer, const char *text, void *arg) {
  (void)c; (void)peer; (void)arg;
  if (ev == TELRISESIP_REGISTER_OK) reg++;
  if (ev == TELRISESIP_REGISTER_FAIL) { fail++; printf("Anmeldung: %s\n", text ? text : "-"); }
  if (ev == TELRISESIP_CALL_RINGING) ringing = 1;
  if (ev == TELRISESIP_CALL_CLOSED) { closed = 1; printf("beendet: %s\n", text ? text : "-"); }
}
static void wait_for(volatile int *v, int ms) { for (int i = 0; i < ms / 50 && !*v; i++) usleep(50000); }
int main(int argc, char **argv) {
  if (argc < 5) return 2;
  setvbuf(stdout, NULL, _IONBF, 0); alarm(20);
  char cfg[512], aor[256], cid[256] = ""; int port = atoi(argv[2]), neu = !strcmp(argv[4], "neu");
  snprintf(cfg, sizeof cfg, "sip_listen %s:15180\nsip_transports tcp\nrtp_ports 30000-30999\n", argv[1]);
  if (telrisesip_start("Telrise Softphone/test", cfg, "g711", eh, NULL)) return 1;
  snprintf(aor, sizeof aor, "<sip:21@anlage.test>;outbound=\"sip:%s:%d;transport=tcp\";regint=600", argv[1], port);
  telrisesip_set_account(aor, NULL, NULL, NULL);
  wait_for(&reg, 5000);
  if (!strcmp(argv[3], "wahl")) {
    if (neu) telrisesip_network_changed();
    printf("Wahl %d\n", telrisesip_dial("sip:21@anlage.test", NULL, NULL, false, cid, sizeof cid));
    wait_for(&ringing, 3000);
    printf("Ergebnis klingelt %d, beendet %d\n", ringing, closed);
  } else {
    for (int fd = 3; fd < 256; fd++) {
      struct sockaddr_in sa; socklen_t l = sizeof sa;
      if (!getpeername(fd, (struct sockaddr *)&sa, &l) && sa.sin_family == AF_INET && ntohs(sa.sin_port) == port)
        shutdown(fd, SHUT_WR);
    }
    if (neu) telrisesip_reset_transports();
    telrisesip_remove_account(); usleep(500000);
    reg = fail = 0;
    telrisesip_set_account(aor, NULL, NULL, NULL);
    wait_for(&reg, 3000);
    printf("Ergebnis angemeldet %d, Fehler %d\n", reg, fail);
  }
  telrisesip_stop(); return 0;
}
