# Ultra Android releases

[Ultra Android](https://github.com/mipmap-ai/ultra-android-ci/actions/workflows/ultra-play.yml) builds [the published Ultra branch](https://github.com/mipmap-ai/t3code/tree/ultra) on GitHub-hosted Linux runners. Delivery is restricted to Google Play internal testing for `ai.mipmap.ultra`. Mac and iOS delivery stay in Xcode Cloud.

## Check a release

1. In Actions, open the newest run with a **bundle** job. A green run with only **select** checked the branch and found no new work.
2. Match the 40-character Ultra revision in **select** to the source repository. The commit in the Actions header belongs to this release repository.
3. Check the **release** summary for the internal version code and revision, then match both in Play Console. A validation run checks signing and [reads Google Play metadata](https://developers.google.com/android-publisher/api-ref/rest/v3/generatedapks/list) for the known version 63 without opening an edit or uploading. A successful upload still needs confirmation from a fresh Play edit.

The scheduled check runs on `main` every five minutes. [GitHub may delay or drop scheduled starts](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). The next run resolves the latest branch head after any running release completes. A small `attempt-<source SHA>` record suppresses repeated builds of the same revision for 60 days, including failures. A newer commit remains eligible. A schedule may be disabled after 60 days of repository inactivity. Check the Actions tab when resuming after a long pause.

## Retry or pause

- For a failed release, inspect the first failed step. If the branch moved, let the next scheduled run pick it up. Otherwise use **Run workflow** on `main` and choose **validate** or **publish** after correcting the cause. Start a new run for a fresh version code. A completed internal release for the same revision is recognized without another upload.
- The repository variable `PLAY_PUBLISH_ENABLED` must be exactly `true` for scheduled or manual publishing. Set it to `false` to pause new publications. Check in-flight jobs before switching publishers. Never overlap Google Play edits from independent publishers.
- The version code is 64 plus the workflow run number. Skipped checks can leave gaps. Preserve the workflow identity. Before replacing the workflow or restarting a legacy publisher, reconcile all Play tracks and reservations. The publisher refuses a version code at or below the Play maximum.
- Check the source revision before upload and again after validation. A mismatch discards the edit. If the commit response is lost, inspect the internal track before retrying. Keep the local release Bots disabled.

## Check a branch before merging

[Ultra checks](https://github.com/mipmap-ai/ultra-android-ci/actions/workflows/ultra-checks.yml) runs the source repository's lint, unused-code, unit, browser, server and Rust checks on free Linux runners, so they don't take memory from a Mac that is running agents. GitHub starts no workflow runs in the source repository, which is why it lives here. Push the branch there, then from its checkout:

```sh
gh workflow run ultra-checks.yml -R mipmap-ai/ultra-android-ci -f revision="$(git rev-parse HEAD)"
```

The run is named after the revision, and its **Ultra checks** job passes only when every needed job passed. Jobs the change can't affect are skipped. It doesn't replace the Xcode Cloud check the source repository requires.

These jobs run unreviewed code. Never give them an environment or a secret, and never let the release workflow restore a cache.

Which jobs run and which may be skipped is tested by `checks_test.py`. After changing that workflow, run it here:

```sh
python3 -B -m unittest checks_test
```

## Credentials and build isolation

Protect `main` with a pull request and restrict both [GitHub environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments) to that branch. The workflow uses read-only GitHub permissions. Supply secrets through the environments as base64-encoded bytes using standard input.

| Environment | Secrets | Purpose |
| --- | --- | --- |
| `ultra-android-build` | `ANDROID_FIREBASE`, `TRANSFER_CERT` | Firebase Android client configuration and the public transfer certificate |
| `ultra-play-internal` | `TRANSFER_KEY`, `UPLOAD_P12`, `UPLOAD_PASSWORD`, `PLAY_PUBLISHER` | Transfer private key, single-key PKCS#12 upload store and password, and the Android Publisher service account |

The build runs mobile tests, Expo prebuild and Gradle for arm64, with debug signing disabled. Only a CMS-encrypted bundle crosses runners. The encrypted artifact expires after one day. The second runner checks the digest, manifest and package, signs with the upload certificate, and verifies the signed bundle. Credentials are restricted to their individual steps. Signed application files stay on that runner and go only to the internal Play track.

The release runner checks out only the six reviewed publisher modules listed in `publisher.sha256`. If they change, review the upstream code and its imports before updating the hashes in a pull request here. Do the same for the pinned actions, bundletool and Python wheels. For a transfer-key rotation, pause publishing, let in-flight runs finish, replace both halves of the pair together and run **validate** before resuming.

## Local checks

From this repository, set `ULTRA` to a clean checkout of the source branch. These checks use no signing material and build no application.

```sh
actionlint .github/workflows/ultra-play.yml
PYTHONPATH="$ULTRA" python3 -B -m unittest mipmap.play.release_test hosted_test
pins="$PWD/publisher.sha256"
(cd "$ULTRA" && shasum -a 256 -c "$pins")
```
