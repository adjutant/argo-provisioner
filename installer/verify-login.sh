#!/usr/bin/env bash
# Run with the SSH account's own interactive login shell. Never source its setup here.
set -eo pipefail
shopt -q login_shell
[[ $- == *i* ]]
cc --version
c++ --version
case "$1" in
    *bsd) gmake --version ;;
    *) make --version ;;
esac
cmake --version
ninja --version
pkg-config --version

if [[ -z ${JAVA_HOME:-} || ! -x "$JAVA_HOME/bin/javac" ]]; then
    echo "Invalid JAVA_HOME: ${JAVA_HOME:-unset}" >&2
    exit 1
fi
if [[ $1 == netbsd ]]; then
    java -version 2>&1 | grep -E 'version "21[."]' || { echo 'Expected Java 21' >&2; exit 1; }
    javac -version 2>&1 | grep -E '^javac 21([.]|$)' || { echo 'Expected javac 21' >&2; exit 1; }
    mvn --version | grep -E 'Java version: 21([.,]|$)' || { echo 'Maven needs JDK 21' >&2; exit 1; }
    uvx --version
else
    java -version
    javac -version
    mvn --version
fi

rustc --version
cargo --version
if [[ $1 == ubuntu || $1 == debian ]]; then
    [[ $(command -v uv) == "$HOME/.local/bin/uv" ]] || { echo "Expected Astral uv in ~/.local/bin" >&2; exit 1; }
fi
uv --version
for tool in python python3; do
    if [[ $(command -v "$tool") != "$HOME/.local/bin/$tool" ]]; then
        echo "Expected ~/.local/bin/$tool on login" >&2
        exit 1
    fi
    "$tool" -c 'import sqlite3, sys; print(sys.version.split()[0], sqlite3.sqlite_version)'
done
go version
nvm --version
node --version
npm --version
echo 'Argo login verified'
