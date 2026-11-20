FROM python:3.13-slim

RUN pip install --no-cache-dir snmpsim==1.2.2 'pysmi>=2.0,<3.0'
WORKDIR /data
COPY tests/fixtures/walks/generic-snmp.snmprec /data/public.snmprec

CMD ["snmpsim-command-responder", "--data-dir=/data", "--agent-udpv4-endpoint=0.0.0.0:161", "--process-user=nobody", "--process-group=nogroup"]
