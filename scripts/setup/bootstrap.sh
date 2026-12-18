#!/usr/bin/env bash
# Create the pinned Python environment (.venv) on Linux or macOS.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: scripts/setup/bootstrap.sh [--python PYTHON] [--simulator wheel|source] [--venv DIR] [--tools | --tools-only]

Creates DIR (default .venv) with the exact library versions of the registered
lab environment (scripts/win/requirements-windows.txt), PyTorch 2.14.0 and
EvoGym 2.0.0, then prints the next commands.

  --python PYTHON      Python 3.10 interpreter (default: python3.10).
                       The registered runs used CPython 3.10.20.
  --simulator wheel    install the EvoGym 2.0.0 wheel from PyPI (default; fast)
  --simulator source   build EvoGym from source at commit f63c649c, as on the
                       Linux lab (needs Git, CMake and a C++ compiler)
  --venv DIR           environment directory (default: .venv); must not exist
  --tools              also create .tools-venv with requirements-tools.txt
  --tools-only         create only .tools-venv (for an existing .venv)
                       (ruff, codespell, detect-secrets, cffconvert)

Example:
  bash scripts/setup/bootstrap.sh && make doctor && make test
USAGE
}

PYTHON=python3.10
SIMULATOR=wheel
VENV=.venv
TOOLS=0
TOOLS_ONLY=0
EVOGYM_COMMIT=f63c649c688adda1accad5f86731aad96606388a
while [[ $# -gt 0 ]]; do
  case "$1" in
    --python) PYTHON="$2"; shift 2 ;;
    --simulator) SIMULATOR="$2"; shift 2 ;;
    --venv) VENV="$2"; shift 2 ;;
    --tools) TOOLS=1; shift ;;
    --tools-only) TOOLS_ONLY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'Unknown option: %s\n\n' "$1" >&2; usage >&2; exit 2 ;;
  esac
done

repo=$(cd "$(dirname "$0")/../.." && pwd)
cd "$repo"
fail() { printf 'bootstrap: %s\n' "$1" >&2; exit 1; }

[[ "$SIMULATOR" == wheel || "$SIMULATOR" == source ]] || fail "--simulator must be wheel or source."
command -v "$PYTHON" >/dev/null 2>&1 || fail "$PYTHON not found. Install CPython 3.10 (3.10.20 recommended) or pass --python."
version=$("$PYTHON" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')
case "$version" in
  3.10.20) ;;
  3.10.*) printf 'bootstrap: WARNING: Python %s; the registered runs used 3.10.20. Pins install, but results may differ in the last digits.\n' "$version" >&2 ;;
  *) fail "Python $version found; Python 3.10 is required. Pass --python /path/to/python3.10." ;;
esac
make_tools() {
  if [[ -e .tools-venv ]]; then
    printf '>> .tools-venv exists; leaving it unchanged\n'
  else
    printf '>> creating .tools-venv with the pinned release tools\n'
    "$PYTHON" -m venv .tools-venv
    nice -n 10 .tools-venv/bin/python -m pip install --no-cache-dir --disable-pip-version-check -r requirements-tools.txt
  fi
}
if [[ "$TOOLS_ONLY" -eq 1 ]]; then
  make_tools
  printf '>> done: .tools-venv is ready for make release-check\n'
  exit 0
fi
[[ -e "$VENV" ]] && fail "$VENV already exists. Remove it, choose another --venv, or pass --tools-only for the release tools alone."

case "$(uname -s)" in
  Darwin) TORCH=(torch==2.14.0) ;;
  Linux) TORCH=(--index-url https://download.pytorch.org/whl/cpu torch==2.14.0+cpu) ;;
  *) fail "Unsupported OS $(uname -s). On Windows use scripts/setup/bootstrap.ps1." ;;
esac

printf '>> creating %s with Python %s\n' "$VENV" "$version"
"$PYTHON" -m venv "$VENV"
PY="$VENV/bin/python"
PIP=("$PY" -m pip install --no-deps --no-cache-dir --disable-pip-version-check)

pins=$(mktemp)
trap 'rm -f "$pins"' EXIT
# colorama is pytest's Windows-only dependency; it is not on the Linux lab.
grep -v '^colorama==' scripts/win/requirements-windows.txt > "$pins"

printf '>> installing the pinned lab libraries\n'
nice -n 10 "${PIP[@]}" -r "$pins"
printf '>> installing PyTorch\n'
nice -n 10 "${PIP[@]}" "${TORCH[@]}"

if [[ "$SIMULATOR" == wheel ]]; then
  printf '>> installing the EvoGym 2.0.0 wheel\n'
  nice -n 10 "${PIP[@]}" --only-binary=:all: evogym==2.0.0
else
  command -v git >/dev/null 2>&1 || fail "git not found (needed for --simulator source)."
  command -v cmake >/dev/null 2>&1 || fail "cmake not found (needed for --simulator source)."
  src="external/evogym"
  if [[ ! -d "$src/.git" ]]; then
    printf '>> cloning EvoGym into %s\n' "$src"
    nice -n 10 git clone --recursive https://github.com/EvolutionGym/evogym.git "$src"
  fi
  git -C "$src" checkout --detach "$EVOGYM_COMMIT"
  git -C "$src" submodule update --init --recursive
  printf '>> building EvoGym %s from source\n' "${EVOGYM_COMMIT:0:8}"
  CMAKE_POLICY_VERSION_MINIMUM=3.5 nice -n 10 "${PIP[@]}" --no-build-isolation "$src"
fi

if [[ "$TOOLS" -eq 1 ]]; then
  make_tools
fi

"$PY" -c "import evogym.envs, gymnasium, stable_baselines3, torch; print('imports ok: torch', torch.__version__)"
cat <<NEXT
>> done. Next:
   make doctor     # check the environment
   make test       # run the test suite
   . $VENV/bin/activate
NEXT
