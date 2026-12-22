{
  description = "oar3 plugins";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";
    flake-utils.url = "github:numtide/flake-utils";
    #kapack.url = "github:oar-team/nur-kapack?ref=master";
    kapack.url = "gitlab:kairns/kapack?host=gricad-gitlab.univ-grenoble-alpes.fr";
    #kapack.url = "github:oar-team/nur-kapack?ref=dynres";
    #kapack.url = "path:/home/auguste/dev/nur-kapack/dynres";
    kapack.inputs.nixpkgs.follows = "nixpkgs";
    # Sources of OAR used to build kapack's oar-master
    # local checkout: nix develop --override-input oar-src path:/path/to/oar3
    oar-src.url = "github:oar-team/oar3?ref=EnergyAware";
    oar-src.flake = false;
  };

  outputs = { self, nixpkgs, flake-utils, kapack, oar-src }:

    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs { inherit system; };
        # kapack's oar-master, built from the sources of oar-src
        oarpkg = kapack.packages.${system}.oar-master.overridePythonAttrs
          (_: { src = oar-src; });
        
        app = pkgs.python3Packages.buildPythonPackage {
          pname = "oar-plugins";
          version = "0.1.1";
          format = "pyproject";
          src = ./.;
          nativeBuildInputs = [ pkgs.python3Packages.poetry-core ];
          propagatedBuildInputs = [ oarpkg pkgs.python3Packages.redis ];
        };

        packageName = "oar-plugins";
      in {
        packages.${packageName} = app;
        defaultPackage = self.packages.${system}.${packageName};

        devShells = {
            # One dev environment shared by plain terminals and the VS Code
            # terminal: Nix provides python, OAR (kapack) and system tools,
            # uv manages .venv (layered on the nix python) which is activated
            # here and auto-detected by VS Code, so `pytest` behaves the same
            # everywhere.
            default = pkgs.mkShell {
              packages = with pkgs; [
                python3
                uv
                postgresql
                pre-commit        # no .pre-commit-config.yaml yet (no-op)
                oarpkg    # OAR3 + all its python dependencies
              ];
              shellHook = ''
                # Repair .venv if it is missing, poisoned or inconsistent:
                #  - poisoned: `uv pip install oar` (the unrelated PyPI
                #    package) replaced OAR3, so `import oar.lib` fails
                #  - inconsistent: OAR's nix closure puts its own pytest on
                #    PYTHONPATH (ahead of the venv), so the venv's pytest
                #    script must be the *same version* or it crashes
                if [ ! -x .venv/bin/python ] \
                  || ! .venv/bin/python -c 'import oar.lib' 2>/dev/null \
                  || ! .venv/bin/python -c 'import src.custom_scheduling' 2>/dev/null \
                  || ! .venv/bin/pytest --version >/dev/null 2>&1; then
                  echo "[oar3-plugins] setting up .venv with uv ($(command -v python3))"
                  uv venv -q --clear --python "$(command -v python3)"
                  source .venv/bin/activate
                  pt_ver="$(python -c 'import _pytest; print(_pytest.__version__)' 2>/dev/null || true)"
                  if [ -n "$pt_ver" ]; then
                    uv pip install -q "pytest==$pt_ver" -e .
                  else
                    uv pip install -q pytest -e .
                  fi
                fi
                if [ -f .venv/bin/activate ]; then
                  source .venv/bin/activate
                fi
                uv pip install fakeredis sphinx sphinx_rtd_theme -q
              '';
            };
        };
    });
}
