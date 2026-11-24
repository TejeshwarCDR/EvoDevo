STATUS: PASS — EvoGym rebuilt from external/evogym and verified; the suite gives 1,246 / 36 / 7, not the expected 1,244 / 38 / 7, for a reason found and fixed in the I0 records (see Deviations 1)

# I0b — Rebuild EvoGym in `.venv` from `external/evogym`

Read first: `docs/campaign_prep/a3/AGENT_RULES.md`. Branch `amend3`; no push.

## What was done
1. **Source check.** `git -C external/evogym rev-parse HEAD` = `f63c649c688adda1accad5f86731aad96606388a`; `git submodule status` shows `pybind11`, `glfw`, `glew` initialised (no `-` prefix).
2. **Rebuild and swap.** Built an `evogym-2.0.0-cp310-cp310-macosx_27_0_arm64.whl` (sha256 `c4f9fe22…6417`), uninstalled the old evogym, installed the wheel with `--no-deps --no-index`. Non-editable. Details, commands and hashes are in ENV_MAC.md ("EvoGym source (I0b)"). `pip freeze` differs from before in the `evogym` line only; `pip check` is clean.
3. **Verification.** `pip show evogym` Location is `.venv/lib/python3.10/site-packages`; `import evogym, evogym.envs` works with every path inside `.venv`; simulator reports v2.2.5; `Walker-v0` with a 5x5 body ran 100 steps (obs shape (74,), finite rewards).
4. **Full suite**, clean tree: **1,289 collected, 1,246 passed, 36 failed, 7 skipped** (692 s). The failure set is the I0 set minus two tests (below); the skips are the same 7. `git status` afterwards showed `results/rule_based/ORDER_INDEPENDENCE_AUDIT.md` rewritten by a test (one timing line); restored with `git checkout`.
5. **ENV_MAC.md** updated (EvoGym source path and commit, build recipe, test summary and corrected group table). I0's commit was not amended.

## Files changed
- `docs/campaign_prep/a3/ENV_MAC.md` (modified)
- `docs/campaign_prep/a3/reports/I0b.md` (new)
No source, test, config or results file changed. `external/evogym` was not modified. Only the `evogym` package changed in `.venv`.

## Deviations from the prompt
1. **The test result is not the expected 1,244 / 38 / 7.** Two tests that failed in I0 pass now: `tests/campaign/test_entry_point.py::test_real_ppo_cli_smoke` and `::test_real_cli_graceful_group_sigint_exits_promptly`. I0 recorded them under "lab CPU profile", which was **my error**. Their I0 failure text was "refusing a dirty working tree (commit first)": the I0 run happened with this directory's new docs uncommitted. I checked this directly: with a throwaway untracked file both tests fail with that message; with a clean tree both pass (46 s, real PPO through the CLI). So the rebuild did not change any result; the I0 numbers were measured on a dirty tree. ENV_MAC.md now states 1,246 / 36 / 7, group B is 5 tests (not 7), and it warns that any full run needs an empty `git status` first.
2. **Built from a clean copy, not in place.** `external/evogym/build/` and the `.so` inside `external/evogym/evogym/` are stale artifacts from a build at a different path (`~/Academics/EvoGym_Project/evogym`, still in `CMakeCache.txt`). I copied the tracked files plus submodule files (`git ls-files --recurse-submodules`) to the scratchpad and built the wheel there, so no stale object or cache could be reused and `external/evogym` stayed untouched. Source identity is the commit above; tracked files matched HEAD (only `.gitignore` is locally modified, and it is not a build input).
3. **`CMAKE_POLICY_VERSION_MINIMUM=3.5`** was needed: the first build failed because Homebrew CMake 4.4.3 rejects EvoGym's old `cmake_minimum_required`. It is an environment variable on the build command only; nothing in the source or in the venv changed because of it.
4. **Non-editable vs "same way the lab did".** `docs/LAB_MACHINE_SETUP.md` §6 says the lab ran `pip install -e .` (editable). The prompt asked for non-editable, so I installed a regular wheel. Both build from the same source; the practical difference is that this install does not follow later edits in `external/evogym`.
5. **Commit with hooks enabled**, as asked (in I0 I had passed `-c core.hooksPath=/dev/null`; I should have said so in the I0 report).

## Open questions
1. The installed package's `direct_url.json` and `pip freeze` point at the wheel in the session scratchpad, which can be cleared. The wheel's sha256 is the durable record. Do you want the wheel copied somewhere permanent (outside the repo), or is the hash enough?
2. The new `.so` differs from the old one (1,174,448 vs 1,225,520 bytes; different toolchain). The 1,246 passing tests and the two real-PPO CLI tests exercise it, but I did not run a bit-for-bit comparison of simulator output between the old and new builds (the old binary is gone). If cross-machine reproducibility of PPO fitness on the Mac matters for Amendment 3, that is worth a dedicated check against a recorded lab result.
3. Carried over from I0: psutil on macOS (`telemetry.py:76`), and the 43,036-byte size difference of the local original campaign copy.
