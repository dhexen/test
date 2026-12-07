FROM alpine:3
RUN apk add --no-cache dnsmasq
ENTRYPOINT ["dnsmasq", "-k", "--log-facility=-", "--conf-file=/etc/dnsmasq-minipc.conf"]
