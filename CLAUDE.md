# Kiek: rules for changes

## Always bump versions

Every change that ships gets a version bump in the same pull request. Don't wait to be asked.

- **Home Assistant integration:** bump `version` in `custom_components/kiek/manifest.json` (patch for fixes and assets, minor for features). The release workflow then publishes `v<version>` for HACS.
- **Android app:** the version comes from the build number automatically. Mention the new APK in the pull request.
- **Pi app:** updates straight from git. Bump `server_version` in `kiek/server.py` when the Pi app changes.
