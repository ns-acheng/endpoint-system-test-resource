#!/bin/bash
# Weekly off-box copy of the newest daily results-DB backup: DB server -> SYS-08 (W11-26H1-AUSTIN-SYS-08).
# Runs on the DB server from the crontab line `# db-offbox`; output goes to /home/nsadmin/db_offbox.log.
#
#   1. take the newest daily-* folder that has a manifest.json,
#   2. refuse to go on unless the target answers hostname AUSTIN-SYS-08 (the delete in step 5 must never hit another box),
#   3. rsync the folder to /mnt/c/db_offbox/ (the SYS-08 ssh lands in WSL; C: is a Windows drive, so no owner, group, mode or
#      file times, and --inplace because the drive does not allow temp files),
#   4. read both sides back: the sha256 of every file must be equal,
#   5. keep the newest KEEP folders on SYS-08 and delete older daily-* folders THERE only,
#   6. write /home/nsadmin/db_offbox.ok (one line: time and folder) for the health check.
# The SYS-08 password is read from /home/nsadmin/.offbox_pass (mode 600, on the DB server only; never in the repo).
# 7. also mirrors the cold store folder to C:\db_offbox_store (add and update only, sha256 checked, see below).
# 8. also mirrors the ai_chat data folder to C:\db_offbox_chat (same rule, one retry because the chat server appends).
# UNDO: remove the crontab line and run cron_install.py; delete C:\db_offbox, C:\db_offbox_store and C:\db_offbox_chat on SYS-08,
#       ~/.offbox_pass, ~/db_offbox.ok, ~/db_offbox_store.ok and ~/db_offbox_chat.ok here.
set -u

BACKUPS=/home/nsadmin/grs_tools/db_backups
HOST=10.136.212.15
EXPECT_HOST=AUSTIN-SYS-08
DEST=/mnt/c/db_offbox
KEEP=4
PASSFILE=/home/nsadmin/.offbox_pass
OKFILE=/home/nsadmin/db_offbox.ok

say() { echo "$(date -u +%FT%TZ) $*"; }
fail() { say "FAIL $*"; exit 1; }

[ -r "$PASSFILE" ] || fail "no readable password file $PASSFILE"
SSHPASS=$(cat "$PASSFILE")
export SSHPASS
SSHO="-o StrictHostKeyChecking=no -o ConnectTimeout=10 -o ServerAliveInterval=5"

SRC=$(ls -d "$BACKUPS"/daily-*/ 2>/dev/null | sort | tail -1)
SRC=${SRC%/}
[ -n "$SRC" ] && [ -f "$SRC/manifest.json" ] || fail "no daily-* backup with a manifest.json under $BACKUPS"
NAME=$(basename "$SRC")

HN=$(timeout 30 sshpass -e ssh $SSHO "nsadmin@$HOST" hostname 2>/dev/null | tr -d '\r\n')
[ "$HN" = "$EXPECT_HOST" ] || fail "target answered hostname '$HN', expected $EXPECT_HOST"

timeout 600 rsync -r --inplace --no-perms --no-owner --no-group --no-times \
  --rsync-path="mkdir -p $DEST && rsync" -e "sshpass -e ssh $SSHO" \
  "$SRC/" "nsadmin@$HOST:$DEST/$NAME/" || fail "rsync of $NAME exit $?"

LOCAL_SUMS=$(cd "$SRC" && sha256sum -- * | sort -k2)
REMOTE_SUMS=$(timeout 120 sshpass -e ssh $SSHO "nsadmin@$HOST" "cd $DEST/$NAME && sha256sum -- * | sort -k2" 2>/dev/null)
[ -n "$LOCAL_SUMS" ] && [ "$LOCAL_SUMS" = "$REMOTE_SUMS" ] || fail "sha256 of $NAME differs between the DB server and SYS-08"
FILES=$(echo "$LOCAL_SUMS" | wc -l)

timeout 60 sshpass -e ssh $SSHO "nsadmin@$HOST" \
  "cd $DEST && ls -d daily-* 2>/dev/null | sort | head -n -$KEEP | xargs -r rm -rf" || fail "retention on SYS-08"
KEPT=$(timeout 30 sshpass -e ssh $SSHO "nsadmin@$HOST" "cd $DEST && ls -d daily-* | wc -l" 2>/dev/null | tr -d '\r\n')

echo "$(date -u +%FT%TZ) $NAME" > "$OKFILE"
say "OK $NAME files=$FILES sha256=equal kept=$KEPT on $EXPECT_HOST"

# 7. the cold store (rebuild inputs of the DB, see systest_db_harvest_daily.py): a mirror, never trimmed, so a build that Jenkins has
#    rotated out stays on a second box. rsync only adds and updates (no --delete); the sha256 of every file must be equal.
#    A failure here is logged and does not touch $OKFILE, which belongs to the backup above.
STORE=/home/nsadmin/grs_store/systest_db_store
DEST_STORE=/mnt/c/db_offbox_store
STORE_OK=/home/nsadmin/db_offbox_store.ok
if [ -d "$STORE" ]; then
  timeout 900 rsync -r --inplace --no-perms --no-owner --no-group --no-times \
    --rsync-path="mkdir -p $DEST_STORE && rsync" -e "sshpass -e ssh $SSHO" \
    "$STORE/" "nsadmin@$HOST:$DEST_STORE/" || fail "rsync of the cold store exit $?"
  LS=$(cd "$STORE" && find . -type f -print0 | sort -z | xargs -0 sha256sum)
  RS=$(timeout 300 sshpass -e ssh $SSHO "nsadmin@$HOST" "cd $DEST_STORE && find . -type f -print0 | sort -z | xargs -0 sha256sum" 2>/dev/null)
  # the mirror may hold more files than the store (a build moved away here stays there); every local file must be there, equal
  MISSING=$(comm -23 <(echo "$LS" | sort) <(echo "$RS" | sort) | wc -l)
  [ -n "$LS" ] && [ "$MISSING" = "0" ] || fail "cold store: $MISSING file(s) missing or different on SYS-08"
  echo "$(date -u +%FT%TZ) $(echo "$LS" | wc -l) files" > "$STORE_OK"
  say "OK cold store files=$(echo "$LS" | wc -l) sha256=equal on $EXPECT_HOST"
fi

# 8. the ai_chat data (messages, read receipts, thread names): files outside the repo and outside the DB, so neither the daily
#    backup nor the cold store holds them. Same mirror rule as the cold store. The chat server appends while this runs, so a
#    mismatch is retried once before it counts as a failure. Written to C:\db_offbox_chat.
CHAT=/home/nsadmin/ai_chat_data
DEST_CHAT=/mnt/c/db_offbox_chat
CHAT_OK=/home/nsadmin/db_offbox_chat.ok
if [ -d "$CHAT" ]; then
  for TRY in 1 2; do
    timeout 300 rsync -r --inplace --no-perms --no-owner --no-group --no-times \
      --rsync-path="mkdir -p $DEST_CHAT && rsync" -e "sshpass -e ssh $SSHO" \
      "$CHAT/" "nsadmin@$HOST:$DEST_CHAT/" || fail "rsync of the ai_chat data exit $?"
    LC=$(cd "$CHAT" && find . -type f -print0 | sort -z | xargs -0 sha256sum)
    RC=$(timeout 120 sshpass -e ssh $SSHO "nsadmin@$HOST" "cd $DEST_CHAT && find . -type f -print0 | sort -z | xargs -0 sha256sum" 2>/dev/null)
    CMISS=$(comm -23 <(echo "$LC" | sort) <(echo "$RC" | sort) | wc -l)
    [ -n "$LC" ] && [ "$CMISS" = "0" ] && break
  done
  [ -n "$LC" ] && [ "$CMISS" = "0" ] || fail "ai_chat data: $CMISS file(s) missing or different on SYS-08 after 2 tries"
  echo "$(date -u +%FT%TZ) $(echo "$LC" | wc -l) files" > "$CHAT_OK"
  say "OK ai_chat data files=$(echo "$LC" | wc -l) sha256=equal on $EXPECT_HOST"
fi
