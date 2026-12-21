-- Rand-Proxy: Chat der Apps mit fremden XMPP-Servern. Prosody macht nur Server-zu-Server (s2s, TLS, Dialback);
-- Konten, Anmeldungen und Speicher gibt es nicht. Nachrichten von draußen gehen durch den Tunnel an telrise
-- (xmpp.py), die ausgehenden holt ein Long-Poll dort ab. Wer wem schreiben darf, entscheidet die Zentrale.
-- Text und Adressen stehen nie im Protokoll.
module:set_global();

local http = require "prosody.net.http";
local json = require "prosody.util.json";
local st = require "prosody.util.stanza";
local jid = require "prosody.util.jid";

local basis = module:get_option_string("telrise_url");            -- http://<Zentrale im Tunnel>:8091
local token = module:get_option_string("telrise_token");
local kopf = { ["Authorization"] = "Bearer " .. token, ["Content-Type"] = "application/json" };

local RECEIPTS, MARKER, HINTS = "urn:xmpp:receipts", "urn:xmpp:chat-markers:0", "urn:xmpp:hints";
local ENC = { { "encrypted", "eu.siacs.conversations.axolotl" }, { "encrypted", "urn:xmpp:omemo:1" },
	{ "encrypted", "urn:xmpp:omemo:2" }, { "x", "jabber:x:encrypted" }, { "openpgp", "urn:xmpp:openpgp:0" } };
local FRIST_EIN, WARTEN, WACHE = 15, 25, 45;

local function anfrage(methode, pfad, daten, frist, fertig)
	local erledigt = false;
	local function einmal(code, d)
		if erledigt then return; end
		erledigt = true;
		fertig(code, d);
	end
	http.request(basis .. "/client/v1/standort/xmpp/" .. pfad,
		{ method = methode, headers = kopf, body = daten and json.encode(daten) or nil },
		function(antwort, code)
			einmal(tonumber(code) or 0, type(antwort) == "string" and json.decode(antwort) or nil);
		end);
	module:add_timer(frist, function() einmal(0, nil); end);
end

-- Antwort der Zentrale -> Fehler für den Absender
local function ablehnung(code)
	if code == 404 then return "cancel", "item-not-found", nil; end
	if code == 403 then return "auth", "forbidden", nil; end
	if code == 429 then return "wait", "resource-constraint", nil; end
	if code == 400 then return "modify", "not-acceptable", "Nachricht zu lang oder nicht lesbar"; end
	return "wait", "recipient-unavailable", nil;
end

local function status(id, was, grund, von)
	anfrage("POST", "status", { id = id, status = was, grund = grund, von = von }, FRIST_EIN, function() end);
end

local function unsere_id(s)
	return tonumber(tostring(s or ""):match("^telrise%-(%d+)$") or nil);
end

function module.add_host(host)
	local function nachricht(event)
		local origin, stanza = event.origin, event.stanza;
		local art, von = stanza.attr.type, jid.bare(stanza.attr.from);
		if art == "error" then
			local id = unsere_id(stanza.attr.id);
			if id then
				local _, grund = stanza:get_error();
				status(id, "fehler", grund, von);
			end
			return true;
		end
		local quittung = stanza:get_child("received", RECEIPTS) or stanza:get_child("received", MARKER);
		if quittung then
			local id = unsere_id(quittung.attr.id);
			if id then status(id, "zugestellt", nil, von); end
			return true;
		end
		local gelesen = stanza:get_child("displayed", MARKER);
		if gelesen then
			local id = unsere_id(gelesen.attr.id);
			if id then status(id, "gelesen", nil, von); end
			return true;
		end
		if art == "groupchat" then
			origin.send(st.error_reply(stanza, "cancel", "service-unavailable"));
			return true;
		end
		if art == "headline" then return true; end
		for _, e in ipairs(ENC) do
			if stanza:get_child(e[1], e[2]) then
				origin.send(st.error_reply(stanza, "modify", "not-acceptable",
					"Verschluesselte Nachrichten (OMEMO, OpenPGP) koennen hier nicht gelesen werden. Bitte unverschluesselt senden."));
				return true;
			end
		end
		local text = stanza:get_child_text("body");
		if not text or text == "" then return true; end          -- Tippanzeige und Ähnliches
		local an = jid.bare(stanza.attr.to);
		anfrage("POST", "ein", { von = von, an = an, text = text, sid = stanza.attr.id }, FRIST_EIN, function(code)
			if code ~= 200 then
				host:log("info", "Nachricht von %s nicht angenommen (%d)", jid.host(von) or "?", code);
				host:send(st.error_reply(stanza, ablehnung(code)));
				return;
			end
			if stanza.attr.id and stanza:get_child("request", RECEIPTS) then
				host:send(st.message({ from = an, to = stanza.attr.from, type = art })
					:tag("received", { xmlns = RECEIPTS, id = stanza.attr.id }):up()
					:tag("store", { xmlns = HINTS }):up());
			end
		end);
		return true;
	end
	host:hook("message/bare", nachricht, 1000);
	host:hook("message/full", nachricht, 1000);
	host:hook("message/host", function() return true; end, 1000);
end

-- ---- Ausgang: Long-Poll zur Zentrale ----
local bis, lauf, seit, zuletzt = 0, 0, os.time(), nil;

local function melden(text)
	if text ~= zuletzt then module:log("info", "%s", text); zuletzt = text; end
end

local function senden(m)
	local domain = jid.host(m.von);
	if not prosody.hosts[domain] then return; end
	module:context(domain):send(st.message({ from = m.von, to = m.an, type = "chat", id = "telrise-" .. m.id })
		:text_tag("body", m.text)
		:tag("request", { xmlns = RECEIPTS }):up()
		:tag("markable", { xmlns = MARKER }):up());
end

local function abholen()
	lauf = lauf + 1;
	local dieser = lauf;
	seit = os.time();
	anfrage("GET", ("aus?bis=%d&warten=%d"):format(bis, WARTEN), nil, WARTEN + 15, function(code, d)
		if dieser ~= lauf then return; end
		if code == 200 and type(d) == "table" and type(d.nachrichten) == "table" then
			melden("mit der Zentrale verbunden");
			for _, m in ipairs(d.nachrichten) do
				local ok, fehler = pcall(senden, m);
				if not ok then module:log("error", "Nachricht %s nicht gesendet: %s", tostring(m.id), tostring(fehler)); end
				bis = math.max(bis, tonumber(m.id) or 0);
			end
			module:add_timer(0, abholen);
		else
			melden(code == 409 and "in der Zentrale ausgeschaltet" or ("Zentrale antwortet nicht (%d)"):format(code));
			module:add_timer(5, abholen);
		end
	end);
end

module:hook_global("server-started", function()
	module:add_timer(1, function() abholen(); end);
	module:add_timer(WACHE, function()                         -- hängt der Abruf, beginnt ein neuer
		if os.time() - seit > WARTEN + 30 then abholen(); end
		return WACHE;
	end);
end);
