#!/usr/bin/env bash
# Xcode build phase of the Mac app: builds the `tpcloud` command (the client, from cli/) for this
# Mac, with its own Info.plist inside (its bundle id, which its sandbox needs when it runs from
# Terminal on its own), puts it in TPCloud.app/Contents/Helpers and signs it with its entitlements.
set -euo pipefail
export PATH="/nix/var/nix/profiles/default/bin:$HOME/.nix-profile/bin:$HOME/.cargo/bin:/opt/homebrew/bin:$PATH"
helpers="$SRCROOT/Helpers"
cli="$SRCROOT/../../cli"
if cargo --version >/dev/null 2>&1; then cargo=(cargo); else cargo=(nix shell nixpkgs#cargo nixpkgs#rustc -c cargo); fi
(cd "$cli" && RUSTFLAGS="-C link-arg=-Wl,-sectcreate,__TEXT,__info_plist,$helpers/tpcloud-Info.plist" \
  "${cargo[@]}" build --release --no-default-features --target-dir target/mac-app)
dest="$TARGET_BUILD_DIR/$CONTENTS_FOLDER_PATH/Helpers"
built="$cli/target/mac-app/release/tpcloud"
last="$DERIVED_FILE_DIR/tpcloud.embedded"
# Unchanged since the last build: left alone, so the app's signature (made after this phase) stays valid.
if [[ -f "$dest/tpcloud" && -f "$last" ]] && cmp -s "$built" "$last"; then exit 0; fi
mkdir -p "$dest" "$DERIVED_FILE_DIR"
cp "$built" "$dest/tpcloud"
cp "$built" "$last"
codesign --force --sign "${EXPANDED_CODE_SIGN_IDENTITY:--}" --options runtime --timestamp=none \
  --identifier com.migueltaibo.tpcloud.cli --entitlements "$helpers/tpcloud.entitlements" "$dest/tpcloud"
