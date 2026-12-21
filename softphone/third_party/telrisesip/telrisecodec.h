/*
 * telrisecodec.h – Umschalten auf H.265 zwischen Telrise-Apps.
 *
 * Asterisk handelt mit jeder Seite getrennt aus und nennt dem Anrufer auch H.265, wenn das Gerät am anderen Ende nur
 * H.264 kann (Cisco 8845). Aus dem SDP ist also nicht zu erkennen, was die Gegenstelle versteht. Deshalb beginnt jede App
 * mit H.264 und legt in jedes H.264-Schlüsselbild einen SEI-Block („ich kann H.265“). Andere Dekodierer überlesen ihn.
 * Sieht telrisesip den Block oder H.265 von der Gegenstelle, sendet es selbst H.265, sonst wieder H.264.
 */
#ifndef TELRISECODEC_H
#define TELRISECODEC_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <re.h>
#include <re_h265.h>

/* NAL 6 (SEI), Typ 5 (user_data_unregistered), 17 Byte: UUID und Fähigkeiten (Bit 0 = H.265), Ende. Ohne Nullbytes,
 * damit kein Emulation-Prevention nötig ist. */
static const uint8_t telrise_sei[21] = {
	0x06, 0x05, 0x11,
	0x7a, 0x1c, 0x5e, 0x42, 0x9d, 0x31, 0x4b, 0xa8, 0x8f, 0x26, 0xd7, 0x63, 0xe5, 0x4c, 0x91, 0x3b,
	0x81, 0x80
};

/* Ist die NAL-Einheit p (ohne Startcode) unser Block mit H.265? */
static inline bool telrise_sei_h265(const uint8_t *p, size_t n)
{
	return n >= 20 && 0 == memcmp(p, telrise_sei, 19) && (p[19] & 1);
}

struct video;

/* Erste NAL-Einheit mit Typ von..bis im Annex-B-Block (Zeiger hinter den Startcode) oder NULL */
static inline const uint8_t *telrise_nal(const uint8_t *p, size_t n, bool h265, unsigned von, unsigned bis)
{
	const uint8_t *end = p + n, *r = h264_find_startcode(p, end);
	while (r < end) {
		while (r < end && !*r)
			r++;
		r++;
		if (r < end) {
			const unsigned t = h265 ? (r[0] >> 1) & 0x3f : r[0] & 0x1f;
			if (t >= von && t <= bis)
				return r;
		}
		r = h264_find_startcode(r, end);
	}
	return NULL;
}

/* Schlüsselbild und SPS, je Codec */
static inline const uint8_t *telrise_key(const uint8_t *p, size_t n, bool h265)
{
	return h265 ? telrise_nal(p, n, true, 16, 21) : telrise_nal(p, n, false, 5, 5);
}

static inline const uint8_t *telrise_sps(const uint8_t *p, size_t n, bool h265)
{
	return h265 ? telrise_nal(p, n, true, 33, 33) : telrise_nal(p, n, false, 7, 7);
}

/* Steht unser SEI-Block im H.264-Bild? */
static inline bool telrise_sei_in(const uint8_t *p, size_t n)
{
	const uint8_t *s = telrise_nal(p, n, false, 6, 6);
	while (s) {
		if (telrise_sei_h265(s, (size_t)(p + n - s)))
			return true;
		s = telrise_nal(s, (size_t)(p + n - s), false, 6, 6);
	}
	return false;
}

/* Ein kodiertes Bild nach out; vor dem Schlüsselbild cfg (Parametersätze, falls sie fehlen) und auf Wunsch der SEI-Block */
static inline int telrise_bild(struct mbuf *out, const uint8_t *p, size_t n, const struct mbuf *cfg, bool h265, bool sei)
{
	static const uint8_t sc[3] = {0, 0, 1};
	const uint8_t *key = telrise_key(p, n, h265);
	int err = 0;

	mbuf_rewind(out);
	if (key && cfg && cfg->end && !telrise_sps(p, n, h265))
		err = mbuf_write_mem(out, cfg->buf, cfg->end);
	if (key && sei && !h265 && key - p >= 3) {
		const size_t vor = (size_t)(key - p) - 3;
		err |= mbuf_write_mem(out, p, vor);
		err |= mbuf_write_mem(out, sc, sizeof(sc));
		err |= mbuf_write_mem(out, telrise_sei, sizeof(telrise_sei));
		return err | mbuf_write_mem(out, p + vor, n - vor);
	}
	return err | mbuf_write_mem(out, p, n);
}

/* H.265-RTP (RFC 7798) nach Annex-B anhängen. *weg: Paket gehört zu einem verlorenen Bruchstück, nichts weiter tun. */
static inline int telrise_h265_rtp(struct mbuf *out, size_t *frag_start, bool *frag, uint16_t *frag_seq,
				   struct mbuf *mb, uint16_t seq, bool *weg)
{
	static const uint8_t sc[3] = {0, 0, 1};
	struct h265_nal hdr;
	int err;

	*weg = false;
	if (mbuf_get_left(mb) < H265_HDR_SIZE)
		return EBADMSG;
	err = h265_nal_decode(&hdr, mbuf_buf(mb));
	if (err)
		return err;
	mbuf_advance(mb, H265_HDR_SIZE);
	if (*frag && hdr.nal_unit_type != H265_NAL_FU) {
		out->pos = out->end = *frag_start;
		*frag = false;
	}
	if (hdr.nal_unit_type <= 40) {
		mb->pos -= H265_HDR_SIZE;
		err = mbuf_write_mem(out, sc, sizeof(sc));
		return err | mbuf_write_mem(out, mbuf_buf(mb), mbuf_get_left(mb));
	}
	if (hdr.nal_unit_type == H265_NAL_FU) {
		if (mbuf_get_left(mb) < 1)
			return EBADMSG;
		const uint8_t v = mbuf_read_u8(mb);
		if (v & 0x80) {
			if (*frag)
				out->pos = out->end = *frag_start;
			*frag_start = out->pos;
			*frag = true;
			hdr.nal_unit_type = v & 0x3f;
			err = mbuf_write_mem(out, sc, sizeof(sc));
			err |= h265_nal_encode_mbuf(out, &hdr);
		}
		else if (!*frag || rtp_seq_diff(*frag_seq, seq) != 1) {
			if (*frag)
				out->pos = out->end = *frag_start;
			*frag = false;
			*weg = true;
			return 0;
		}
		err |= mbuf_write_mem(out, mbuf_buf(mb), mbuf_get_left(mb));
		if (v & 0x40)
			*frag = false;
		*frag_seq = seq;
		return err;
	}
	if (hdr.nal_unit_type != H265_NAL_AP)
		return EPROTO;
	while (!err && mbuf_get_left(mb) >= 2) {
		const uint16_t len = ntohs(mbuf_read_u16(mb));
		if (mbuf_get_left(mb) < len)
			return EBADMSG;
		err = mbuf_write_mem(out, sc, sizeof(sc));
		err |= mbuf_write_mem(out, mbuf_buf(mb), len);
		mbuf_advance(mb, len);
	}
	return err;
}

#ifdef __cplusplus
extern "C" {
#endif
/* Aus dem Dekodierer: Die Gegenstelle von vid versteht H.265 (bzw. nicht). Aus jedem Thread. */
void telrisesip_peer_h265(const struct video *vid, bool kann);
/* Für den H.264-Kodierer: SEI-Block mitschicken? */
bool telrisesip_biete_h265(const struct video *vid);
#ifdef __cplusplus
}
#endif
#endif
