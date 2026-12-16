# Benchmarking on Habrok

These steps run a proteus-bench suite as a Slurm job on Habrok and publish the run from
the interactive node. They start from a PROTEUS install made with the
[PROTEUS Habrok guide](https://proteus-framework.org/PROTEUS/How-to/habrok_cluster_guide),
with conda or with pixi.

1. On the interactive node, load the PROTEUS environment and create the proteus-bench
   environment with its Python (the system `python3` is too old):

    ```bash
    conda activate proteus  # pixi: cd ~/PROTEUS && source .proteus-env.sh && eval "$(~/.pixi/bin/pixi shell-hook)"
    python -m venv ~/.venvs/proteus-bench
    ~/.venvs/proteus-bench/bin/pip install -U "pip>=26.2.2" "certifi>=2026.10.19"
    ~/.venvs/proteus-bench/bin/pip install "proteus-bench[analysis,publish,report] @ git+https://github.com/egpbos/proteus-bench"
    ```

2. In the same shell, in the PROTEUS folder, fetch the data of the default suite. The run is
   offline, so missing data fails it:

    ```bash
    proteus get surfaces
    proteus get interiordata --config-path input/all_options.toml
    ```

    The PROTEUS installer fetches the stellar and spectral data the suite needs.
    `proteus doctor` checks for CVODE and the environment variables; without CVODE the
    default suite stops.

3. Copy [habrok.sbatch](habrok.sbatch), change its environment lines if you installed with
   pixi, and submit it:

    ```bash
    sbatch --export=ALL,SUITE=dummy habrok.sbatch  # a few minutes: checks the setup
    sbatch habrok.sbatch                           # the default suite
    ```

    The job asks for 1 core, 8 GB and 2 hours. On an AMD EPYC 7763 node the default
    suite took 42 min and peaked at 3.8 GB.
    The run directory is `/scratch/$USER/bench-runs/<run_id>/`, and the job log is
    `proteus-bench_<job id>.out` in the folder you submitted from.

4. On the interactive node, publish the run as in "Publishing" in the README:

    ```bash
    ~/.venvs/proteus-bench/bin/proteus-bench publish /scratch/$USER/bench-runs/<run_id>
    ```

    This pushes to the store repository over HTTPS, so you need write access to it, and
    git on Habrok needs your GitHub login, for example through `gh auth login` and
    `gh auth setup-git`.

If the default suite stops with "SOCRATES is out of date" or AGNI fails to precompile,
AGNI was built against another SOCRATES (`RAD_DIR` is kept in its Julia cache). Rebuild
it in the PROTEUS folder with `bash tools/get_agni.sh 0`, with the environment of step 1
loaded.

All runs use the machine label `habrok`. The record names the CPU model of the node, and
the dashboard keeps a series per CPU model. Keep the PROTEUS checkout clean:
`run` refuses a tree with changes to tracked files.
