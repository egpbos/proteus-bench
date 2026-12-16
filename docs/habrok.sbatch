#!/bin/bash
#SBATCH --job-name=proteus-bench
#SBATCH --cpus-per-task=1
#SBATCH --mem=8G
#SBATCH --time=02:00:00
#SBATCH --output=%x_%j.out
# One proteus-bench run on a Habrok node (docs/habrok.md). Another suite:
#   sbatch --export=ALL,SUITE=dummy habrok.sbatch
set -euo pipefail

# A batch shell does not source ~/.bashrc, so set up the PROTEUS environment here, as in
# run_proteus.sh of the PROTEUS Habrok guide. For a pixi install, replace the two conda
# lines with this one:
#   cd path/to/PROTEUS && source .proteus-env.sh && eval "$(~/.pixi/bin/pixi shell-hook)"
module purge
module load netCDF-Fortran libarchive
eval "$(conda shell.bash hook)"
conda activate proteus

# --timeout stops the run 10 min before the time limit, so the record is still written
srun ~/.venvs/proteus-bench/bin/proteus-bench run --suite "${SUITE:-default}" \
    --machine-label habrok --runs-dir "/scratch/$USER/bench-runs" --timeout 6600
