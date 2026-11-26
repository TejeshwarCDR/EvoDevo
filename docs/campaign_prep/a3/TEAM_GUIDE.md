# EvoDevo on your laptop: the one-page guide (Suhas, Adhi)

**What is running, and why.** Your laptop is running part of Tejeshwar's final-year-project experiment: simulated soft robots that learn to walk, climb, carry and push. It runs quietly in the background as several `python` programs, at low priority, until about 18-19 December. It saves its work all the time, so nothing is lost when it pauses, stops or the laptop restarts. It slows itself down on its own: only 2 workers in the day (09:00-23:00), full speed at night, a 10-minute break every 2 hours, and it pauses when the laptop is too hot, unplugged or short of memory. It sends short status messages to the ntfy app on your phone (Tejeshwar gives you the topic name). It never reads your files.

**The seven desktop shortcuts.** Double-click; a window opens, says what it did, and waits for Enter. Closing that window never changes anything.

| Shortcut | Use it when | What happens |
|---|---|---|
| EvoDevo Status | you want to know what it is doing | one line per campaign in plain words, refreshed every 30 s |
| EvoDevo Freeze | you need the whole laptop for a while | everything pauses (no CPU used) until you press Resume |
| EvoDevo Light mode | heavy use: games, video calls, editing | half speed until you press Resume |
| EvoDevo Resume | you are done with Freeze or Light mode | back to normal (also restarts it after a crash); if Tejeshwar stopped or drained it, it says "ask Tejeshwar" and changes nothing |
| EvoDevo Stop for OA or shutdown | before any online assessment (OA) | stops every EvoDevo program; wait for **SAFE FOR OA** |
| EvoDevo Resume after OA | after the OA | starts it again where it stopped |
| EvoDevo Backup now | Tejeshwar asks you to, or after you plug the backup USB drive back in | copies the results to the backup folder now (it also happens by itself every day at 19:00); never deletes anything and never touches the experiment |

**Before an OA.** 1. Double-click **EvoDevo Stop for OA or shutdown**. 2. Wait (under a minute) until the window shows **SAFE FOR OA: no EvoDevo program is running**. 3. Only then start the OA. If it says **NOT SAFE FOR OA**, press it once more; if it still says NOT SAFE, restart the laptop, press **EvoDevo Stop for OA or shutdown** once more and wait for **SAFE FOR OA**, and tell Tejeshwar. **After the OA:** double-click **EvoDevo Resume after OA**. Until you do, everything stays stopped, even after a restart: the campaign and its temperature reader both start only from a shortcut or a running campaign.

**Heavy use.** Use **EvoDevo Light mode**, or **EvoDevo Freeze** if you need everything. Press **EvoDevo Resume** when you are done.

**Shutdown and restart are fine.** Shut down, restart or let Windows Update restart whenever you need to: it starts again by itself about 2 minutes after you log in. Nothing is lost.

**Unplugging pauses it.** After 2 minutes on battery it freezes itself, and it continues when you plug in again. Keep the laptop plugged in, on a hard surface with the vents free, especially at night.

**Settings to keep (set once, with Tejeshwar).** Settings > System > Power: on AC power, screen off is fine, but *sleep* = **Never**, and closing the lid on AC = **Do nothing**. Settings > Windows Update: pause updates for the campaign weeks, or set active hours to your waking hours.

**What the notifications mean.** Every title starts with your laptop's name, for example `[msi]`.

| Title says | Meaning | What to do |
|---|---|---|
| campaign start, campaign resumed, auto-resume: relaunched, run ... complete, block ... start/end, progress NN% | normal progress | nothing |
| freeze (schedule) / thaw (schedule), freeze (rest) / thaw (rest) | day/night speed change; the 2-hourly break | nothing |
| freeze, resume, light, normal, stop-oa: STOPPED_OA, SAFE FOR OA, resume-after-oa | a shortcut was pressed | nothing, if it was you |
| freeze (battery) | on battery for over 2 minutes | plug in |
| freeze (heat) or **OVERHEAT** (urgent) | the CPU is too hot; it slows down or pauses itself | free the vents, hard surface; if OVERHEAT repeats, tell Tejeshwar |
| no temperature reading ... duty cycling (urgent) | the temperature sensor stopped; it runs slower to be safe | tell Tejeshwar (not urgent) |
| freeze (ram) | memory is low | close some programs |
| disk low (urgent) | C: is nearly full | delete your own big files (never C:\evodevo) and tell Tejeshwar |
| scheduler process GONE (urgent) | it crashed | nothing: it restarts itself within 30 minutes |
| a training hit its CPU-time limit, too little CPU-time timeout headroom (urgent) | the laptop is slower than the experiment allows | tell Tejeshwar |
| auto-resume GAVE UP, stall, infra failure (urgent) | it cannot fix itself | tell Tejeshwar |
| backup OK | the daily 19:00 copy of the results worked | nothing |
| backup FAILED (urgent) | the copy did not work, or the backup folder or USB drive is not there (said at most once a day) | plug the USB drive back in (or check OneDrive), press **EvoDevo Backup now**; if it fails again, tell Tejeshwar. The experiment keeps running either way |
| campaign complete, final summary | this part is finished | nothing |

**Never do these.**
- Never end `python`, `pythonw` or `powershell` processes in Task Manager (use the Stop for OA shortcut instead).
- Never delete, move or rename the folder `C:\evodevo`, and never edit files in it or run `git` there.
- Never install or turn on WSL, Hyper-V, "Virtual Machine Platform", Docker or VirtualBox (OA proctoring flags them, and they change how the laptop runs).
- Never reset or change the power plan (it is set to a maximum processor state of 99 %, which keeps the laptop cooler).
- Never let C: drop below 20 GB free.
- Never delete the `EvoDevo-...` folder in your OneDrive or on the backup USB drive (it is the only copy of the results outside this laptop).
- Never uninstall Python, Git, CMake, uv or the Visual Studio Build Tools, and never disable the "EvoDevo" tasks in Task Scheduler.

**Whom to call.** Tejeshwar (number on the printed copy), for anything above that says "tell Tejeshwar", or anything that worries you. If you cannot reach Tejeshwar and you need the laptop fully, press **EvoDevo Stop for OA or shutdown**: that is always safe.
