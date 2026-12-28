FROM postgres:17-alpine
RUN mkdir -p /backups && chown postgres:postgres /backups && chmod 0700 /backups
COPY backup.sh /usr/local/bin/cloudway-backup
USER postgres
ENTRYPOINT ["/bin/sh", "/usr/local/bin/cloudway-backup"]
CMD ["schedule"]
