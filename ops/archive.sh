#!/bin/sh
# PostgreSQL archive_command. A retry may only observe identical bytes.
set -eu
umask 077
[ "$#" -eq 2 ] && [ -f "$1" ] && [ -d "$2" ] || exit 1
name=${1##*/}
case "$name" in ''|.|..|*[!A-Za-z0-9.]*) exit 1 ;; esac
dest=$2/$name
stage=$(mktemp "$2/.copy.XXXXXXXX")
trap 'rm -f "$stage"' EXIT
cp "$1" "$stage"
case $(uname) in Linux) sync -d "$stage" ;; *) sync ;; esac
if ! ln "$stage" "$dest" 2>/dev/null; then
    [ -f "$dest" ] && [ ! -L "$dest" ] && cmp -s "$stage" "$dest" || exit 1
fi
case $(uname) in Linux) sync -f "$2" ;; *) sync ;; esac
