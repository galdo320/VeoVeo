# Moving a 0.7.x recorder to VeoVeo on Synology

> [!WARNING]
> **The 0.9.20 preview can reject the original 0.7 database during manual import.** Keep the existing project and its backups intact. Wait for a compatible importer to migrate an existing library. For an independent test, start a new installation with empty folders. The in-app update of a 0.9.18 recorder uses a separate path.

<details>
<summary>Historical procedure for compatible versions</summary>

Use **File Station** and **Container Manager**. Migration is optional. The new project uses separate copies of the recorder database and footage. The old project can remain stopped and intact as a rollback option.

## Decide how to start

- **Keep cameras, settings and history.** Follow the copy procedure below before the first start. It requires a healthy 0.7.x database, its matching `secret.key` and the recordings indexed under `/recordings` inside the old containers. Use the same recorder password after migration. Camera logins do not need to be entered again if their keys still match.
- **Try VeoVeo with an empty library.** Use new, empty `config` and `recordings` folders, complete the normal first-time setup, then add cameras when ready. You can use another available web port. The same NAS address also needs UDP port 8189 free, so stop the old project if it uses that port or test on another computer. A trial that has already created `veoveo.db` will skip import. For a later migration, preserve the trial separately and use a new project folder.

## Before the maintenance window

1. **Make and verify a separate backup** of the old configuration, camera key and important footage. Keep the key, database and setup files private. Confirm you know the existing administrator password.
2. In Container Manager, check which shared folders the old containers mount at `/config` and `/recordings`. If a folder is inaccessible in File Station, obtain a complete backup first. Do not use the same mounted folders for both projects.
3. Check free space in DSM. Allow room for a complete second recording library, the copied configuration and two extra working copies of the database and its journal during import. Leave room for normal recording and your configured free-space reserve. Cleanup can resume on the new copy as soon as it starts.
4. With a large archive, allow time for copying and checking every indexed segment. Recording pauses while the old project is stopped. If space or downtime is limited, keep the old archive offline and try a clean installation instead of importing a partial library.

## Copy and start

1. In Container Manager, stop the **entire old project** and verify that all its containers have stopped. Keep it stopped. Finish your backup of the now-stationary configuration and recordings.
2. Extract the Synology package to a **new private shared-folder location**. Follow the supplied Synology setup instructions to generate the project configuration. Do not start the new project yet.
3. In File Station, create `config` and `recordings` beside the new project's Compose file. Use **Copy** for both sets of files. Keep the source folders in place and avoid shortcuts, linked files or nested folders such as `config/config`.
4. Copy the **contents** of the old configuration folder directly into the new `config` folder. Include exactly one original `.db` file with its current name, the matching `secret.key` and all accompanying files such as `-wal`, `-shm` or `-journal`, if present. Keep the filenames unchanged. If the original file is already named `veoveo.db`, the automatic import is skipped.
5. Copy **all contents** of the old recordings folder into the new `recordings` folder, including camera subfolders, dates and hidden thumbnail folders. Wait for both copy operations to finish. Compare sizes and file counts with the originals.
6. In Container Manager, create the new project named **veoveo** from the new folder and its generated Compose file. If that project name is already in use, stop here and preserve the existing project. Start the new services together.

The first start checks the copied database, key and indexed recordings. One service publishes the new `config/veoveo.db` after validation. The others wait. The copied source files remain in place. Existing browser sessions are cleared in the new database. Future starts use `veoveo.db` and skip import.

## Verify or roll back

Sign in with the previous recorder account. Check the camera list, timezone, retention settings, protected events and playback from both recent and older dates. Verify new recordings are appearing. Keep the original project and backup until you are satisfied.

If the logs say **VeoVeo migration stopped**, stop the new project and check the copy against the stated error. Common causes include an extra database, an incorrect key, missing recordings, low free space and insufficient folder permissions. Correct only the new copy while all services are stopped. If the page unexpectedly asks you to create an administrator, stop and check the selected project folder before proceeding.

To undo the move, stop the entire **veoveo** project, preserve any new recordings separately and start the original project with its original folders. No database merge takes place. Do not delete either project or point the old containers at the new folders.

</details>
