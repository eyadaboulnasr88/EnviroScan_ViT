#!/usr/bin/env bash
# Launch the Heliopolis street world.
#   ./run_world.sh            -> with the 3D window (to look around)
#   ./run_world.sh -s         -> server only, no window (what we'll use while streaming)
set -e
cd "$(dirname "$0")"
# Tell Gazebo where our models live so  model://heliopolis_block_a  etc. can be found.
export GZ_SIM_RESOURCE_PATH="$PWD/models${GZ_SIM_RESOURCE_PATH:+:$GZ_SIM_RESOURCE_PATH}"
if [ "$1" = "-s" ]; then
  shift
  exec gz sim -s -r --headless-rendering worlds/heliopolis_street.sdf "$@"
fi
exec gz sim -r --gui-config gui/heliopolis.gui.config worlds/heliopolis_street.sdf "$@"
