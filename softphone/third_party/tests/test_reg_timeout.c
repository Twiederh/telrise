/* Abmelden, waehrend die Anmeldung noch auf Antwort wartet (Server nimmt an, antwortet nie).
 * Absturz auf dem iPhone am 22.12.2026: Nach dem Zeitablauf (32 s) griff die vergessene
 * Anfrage auf die schon freigegebene Anmeldung zu. */
#include <re.h>

static struct sip *sip;
static struct sipreg *reg;
static struct tmr t1, t2, t3;
static int gerufen;

static void resp(int err, const struct sip_msg *msg, void *arg)
{
	(void)msg; (void)arg;
	++gerufen;
	re_printf("Antwort: %m\n", err);
}
static void ende(void *arg)      { (void)arg; re_cancel(); }
static void abmelden(void *arg)  { (void)arg; sipreg_unregister(reg); }
static void freigeben(void *arg) { (void)arg; reg = mem_deref(reg); }
static void still_recv(const struct sa *src, struct mbuf *mb, void *arg)
{
	(void)src; (void)mb; (void)arg;
}

int main(void)
{
	struct udp_sock *still = NULL;
	struct sa la, srv;
	char uri[64];
	int err;

	setbuf(stdout, NULL);
	err  = libre_init();
	err |= sa_set_str(&la, "127.0.0.1", 0);
	err |= udp_listen(&still, &la, still_recv, NULL);
	err |= udp_local_get(still, &srv);
	err |= sip_alloc(&sip, NULL, 32, 32, 32, "test", NULL, NULL);
	err |= sip_transp_add(sip, SIP_TRANSP_UDP, &la);
	if (err)
		return 2;
	re_snprintf(uri, sizeof(uri), "sip:%J", &srv);
	err = sipreg_alloc(&reg, sip, uri, "sip:a@test", NULL, "sip:a@test", 60, "a",
			   NULL, 0, 0, NULL, NULL, false, resp, NULL, NULL, NULL);
	err |= sipreg_send(reg);
	if (err)
		return 2;
	tmr_start(&t1, 1000, abmelden, NULL);
	tmr_start(&t2, 2000, freigeben, NULL);
	tmr_start(&t3, 36000, ende, NULL);
	re_main(NULL);
	re_printf("ok, Antworten: %d\n", gerufen);
	sip_close(sip, true);
	mem_deref(sip);
	mem_deref(still);
	return 0;
}
