#!/bin/sh
umask 077
exec /usr/local/bin/115-workflow enqueue "$@"
