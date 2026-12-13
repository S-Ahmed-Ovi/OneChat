# Postgres with OneChat's role setup built in (no files mounted from the host, so Windows line
# endings or a first start without passwords can no longer break it).
FROM postgres:17-alpine
COPY ensure-roles.sh onechat-entrypoint.sh /usr/local/bin/
RUN sed -i 's/\r$//' /usr/local/bin/ensure-roles.sh /usr/local/bin/onechat-entrypoint.sh \
 && chmod 755 /usr/local/bin/ensure-roles.sh /usr/local/bin/onechat-entrypoint.sh
ENTRYPOINT ["onechat-entrypoint.sh"]
CMD ["postgres"]
