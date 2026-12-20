ARG BASIS
FROM ${BASIS}
COPY update_attrappe.py /attrappe.py
RUN chmod +x /attrappe.py && for f in wg.sh rand_xmpp.py rand_weg.py rand_zeuge.py; do cp /attrappe.py /usr/local/bin/$f; done
ENTRYPOINT ["python3", "/attrappe.py"]
