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
        # kapack's packages (procset, ...) are needed by its oar-master recipe
        pkgs = import nixpkgs {
          inherit system;
          overlays = [ (_: _: kapack.packages.${system}) ];
        };
        # kapack's oar-master recipe, built from the sources of oar-src
        oarpkg = (pkgs.callPackage "${kapack}/pkgs/oar-master" { }).overridePythonAttrs
          (old: { src = oar-src; });
        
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
            default = pkgs.mkShell {
              packages = with pkgs; [
                python3Packages.pytest
                python3Packages.fakeredis
                app
                pre-commit
              ];
            };
        };
    });
}
