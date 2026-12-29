# Materials export, streaming modes: real run

`run.sh` runs `distribution/installer/export-materials.py --target-dir` and `--ssh-target` on a
throwaway GitHub-hosted Ubuntu 24.04 runner (workflow `materials-export-e2e.yml`):

1. Five loop-device ext4 filesystems: the source (holds the rootless Podman storage), a second
   filesystem (the mounted-disk target), a tiny one (no room), a spool for the ssh mode and one owned
   by a second local user `builder` (the ssh target, reached on 127.0.0.1 with a key generated in the
   job).
2. Five public images pinned by digest stand in for the private materials (a stand-in lock marks all
   of them `private_material`; two are exported as `docker-archive` through the lock's
   `archive_format`, as 14 of the 21 real images are, the other three as `oci-archive`; both formats
   are required). The source filesystem is then filled until its free space is smaller
   than the compressed set, so the default staged mode could not work there.
3. Refusals that must change nothing (the target listing and the source usage are compared):
   same filesystem as the Podman storage, no room (directory and ssh), missing target, target of
   another release.
4. Podman stages an `oci-archive` image uncompressed in its `TMPDIR` before it streams the tar. A
   control run before the source is filled (`podman save` of the largest OCI stand-in that fits,
   `TMPDIR` on the source filesystem) proves the peak sampler sees such a spill; the ssh mode refuses
   without `--tmpdir` and with a `--tmpdir` on the source filesystem. Every export and re-run itself
   also runs with `TMPDIR=/mnt/src/tmp` (on the reference machine `/var/tmp` shares the disk with
   the Podman storage), so an exporter that stopped redirecting podman's spool fails the peak checks.
5. Export to the second filesystem and over ssh (podman spool on a fifth filesystem), with the source
   filesystem sampled every 50 ms (peak, not only the end), `sha256sum -c` against `materials.json`
   on both targets, a re-run that skips verified archives, and a re-run that redoes one damaged and
   one missing archive.
6. The installer's own import step (`woow-release.py import_images`) loads both targets into fresh
   Podman storages (`accept.py`), after refusing a tampered checksum index.
7. `result.json`: sizes, formats, source usage peaks and deltas (must stay within 1 MiB), times, every check.
   `same_index_both_modes` is informational: docker-archive entries are byte-identical between the two
   exports, podman's oci-archive tar is not (its temporary OCI layout carries fresh file times).

ssh uses a `known_hosts` line built from the runner's own host key file (no `ssh-keyscan` polling).
Logs and JSON results only; nothing from any other machine is used.
