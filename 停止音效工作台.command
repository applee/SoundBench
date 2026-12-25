#!/bin/bash
set -eu
exec "$(dirname "$0")/service" stop
