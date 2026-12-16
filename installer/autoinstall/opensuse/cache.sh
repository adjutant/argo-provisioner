#!/bin/sh
set -eu
# Leap installs from DVD. Point both the local service and its generated
# repositories at the cache before the first online package transaction.
service=/usr/share/zypp/local/service/openSUSE
if [ -f "$service/repo/repoindex.xml" ]; then
    mkdir -p /etc/zypp/argo/repo
    sed 's|http://cdn.opensuse.org|@CACHE@/opensuse|g' "$service/repo/repoindex.xml" \
        > /etc/zypp/argo/repo/repoindex.xml
    for conf in /etc/zypp/services.d/*.service; do
        [ -f "$conf" ] || continue
        sed -i "s|$service|/etc/zypp/argo|g" "$conf"
    done
fi
for repo in /etc/zypp/repos.d/*.repo; do
    [ -f "$repo" ] || continue
    sed -i 's|http://cdn.opensuse.org/|@CACHE@/opensuse/|g' "$repo"
done
