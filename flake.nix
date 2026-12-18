{
  description = "Grant, project memory and navigation for coding agents";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";

  outputs = { self, nixpkgs }:
    let
      eachSystem = nixpkgs.lib.genAttrs [
        "aarch64-darwin" "x86_64-darwin" "aarch64-linux" "x86_64-linux"
      ];
    in {
      packages = eachSystem (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          python = pkgs.python3Packages;
        in {
          default = python.buildPythonApplication {
            pname = "grant-cli";
            version = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project.version;
            src = self;
            pyproject = true;
            build-system = [ python.setuptools ];
            dependencies = [ python.markdown-it-py python.pydantic python.pyyaml ];
            makeWrapperArgs = [ "--prefix" "PATH" ":" "${pkgs.gitMinimal}/bin" ];
            nativeCheckInputs = [ pkgs.gitMinimal python.pytestCheckHook ];
            pythonImportsCheck = [ "grant.project" ];
            meta = {
              mainProgram = "grant";
              license = pkgs.lib.licenses.mit;
            };
          };
        });
    };
}
