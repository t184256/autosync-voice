{
  description = "Import, synchronize, merge and de-noise voice recordings that have been started almost simultaneously";

  inputs = {
    systems.url = "github:nix-systems/x86_64-linux";
    flake-utils.url = "github:numtide/flake-utils";
    flake-utils.inputs.systems.follows = "systems";
  };

  outputs = { self, nixpkgs, flake-utils, ... }@inputs:
    let
      deps = pyPackages: with pyPackages; [
        click click-default-group
        structlog
        dasbus
        ffmpeg-python
        numpy scipy
      ];
      recordDeps = pyPackages: with pyPackages; [
        pysilero-vad
        pystemd
        sounddevice
        soundfile
      ];
      tools = pkgs: pyPackages: (with pyPackages; [
        pytest pytestCheckHook
        mypy pytest-mypy
      ] ++ [pkgs.ruff]);

      autosync-voice-package = {pkgs, python3Packages}:
        python3Packages.buildPythonPackage {
          pname = "autosync-voice";
          version = "0.0.1";
          src = ./.;
          format = "pyproject";
          propagatedBuildInputs =
            deps python3Packages ++ recordDeps python3Packages;
          nativeBuildInputs = [
            python3Packages.setuptools
            pkgs.wrapGAppsNoGuiHook
          ];
          checkInputs = tools pkgs python3Packages;
          postInstall = "mv $out/bin/autosync_voice $out/bin/autosync-voice";
        };

      overlay = final: prev: {
        pythonPackagesExtensions =
          prev.pythonPackagesExtensions ++ [(pyFinal: pyPrev: {
            autosync-voice = final.callPackage autosync-voice-package {
              python3Packages = pyFinal;
            };
          })];
      };

      overlay-all = nixpkgs.lib.composeManyExtensions [
        overlay
      ];
    in
      flake-utils.lib.eachDefaultSystem (system:
        let
          pkgs = import nixpkgs { inherit system; overlays = [ overlay-all ]; };
          defaultPython3Packages = pkgs.python313Packages;  # force 3.13

          deepfilternet-bin = pkgs.stdenv.mkDerivation {
            # maturin + git Cargo.lock deps = packaging problems
            pname = "deepfilternet-bin";
            version = "0.5.6";
            src = pkgs.fetchurl {
              url = "https://github.com/Rikorose/DeepFilterNet/releases/download/v0.5.6/deep-filter-0.5.6-x86_64-unknown-linux-musl";
              sha256 = "sha256-cHdeJR7uRMDyRRoegzMmz4vLvjBNPnzRKFHm/Ocu99o=";
            };
            phases = [ "installPhase" ];
            installPhase = ''
              mkdir -p $out/bin
              install $src $out/bin/deepfilternet
            '';
          };

          autosync-voice = defaultPython3Packages.autosync-voice;
          gi_path = pkgs.lib.makeSearchPath "lib/girepository-1.0" [
            pkgs.glib.out
          ];
          app = flake-utils.lib.mkApp {
            drv = autosync-voice;
            exePath = "/bin/autosync-voice";
          };
        in
        {
          devShells.default = pkgs.mkShell {
            buildInputs = [(defaultPython3Packages.python.withPackages (
              ps: deps ps ++ recordDeps ps
            ))];
            nativeBuildInputs = (tools pkgs defaultPython3Packages) ++ [
              deepfilternet-bin
              pkgs.portaudio
            ];
            shellHook = ''
              export GI_TYPELIB_PATH=${gi_path}
              export PYTHONASYNCIODEBUG=1
              export PYTHONWARNINGS="error,ignore::gi.PyGIDeprecationWarning"
            '';
          };
          packages.autosync-voice = autosync-voice;
          packages.deepfilternet-bin = deepfilternet-bin;
          packages.default = autosync-voice;
          apps.autosync-voice = app;
          apps.default = app;
        }
    ) // { overlays.default = overlay; } // (
      let
        nixosModule = { config, lib, pkgs, ... }:
          let
            sys = pkgs.stdenv.hostPlatform.system;
            cfg = config.services.autosync-voice;
            pkg = self.packages.${sys}.autosync-voice;
          in {
            options.services.autosync-voice = {
              enable = lib.mkOption {
                description = "Enable autosync-voice service";
                type = lib.types.bool;
                default = false;
              };
              configFile = lib.mkOption {
                description = "Configuration file to use.";
                type = lib.types.path or lib.types.derivation;
                default = "/etc/autosync-voice/config.toml";
              };
              user = lib.mkOption {
                description = "Service user to use";
                type = lib.types.str;
                default = "root";
              };
              record = {
                enable = lib.mkOption {
                  description = "Enable voice recording service";
                  type = lib.types.bool;
                  default = false;
                };
                outDir = lib.mkOption {  # might go away for config
                  description = "Directory to write recordings into";
                  type = lib.types.path or lib.types.derivation;
                  default = "/tmp";
                };
              };
            };
            config = lib.mkMerge [
              (lib.mkIf cfg.enable {
                systemd.services.autosync-voice = {
                  path = [ self.packages.${sys}.deepfilternet-bin ];
                  description = "Automatic importer/aligner of voice recording";
                  wantedBy = [ "multi-user.target" ];
                  environment.AUTOSYNC_VOICE_CONFIG = cfg.configFile;
                  serviceConfig = {
                    ExecStart = "${pkg}/bin/autosync-voice lurk";
                    Restart = "on-failure";
                    User = cfg.user;
                  };
                };
              })
              (lib.mkIf cfg.record.enable {
                systemd.services.autosync-voice-record = {
                  description = "Voice recorder with VAD";
                  wantedBy = [ "multi-user.target" ];
                  environment.AUTOSYNC_VOICE_CONFIG = cfg.configFile;
                  serviceConfig = {
                    Type = "notify";
                    ExecStart = ''
                      ${pkg}/bin/autosync-voice record \
                        --out-dir ${cfg.record.outDir}
                    '';
                    Restart = "always";
                    User = cfg.user;
                    WatchdogSec = 30;
                  };
                };
              })
            ];
          };
        in
        {
          inherit nixosModule;
          nixosModules = {
            autosync-voice = nixosModule;
            default = nixosModule;
          };
        }
    );
}
