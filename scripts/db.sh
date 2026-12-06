#!/usr/bin/env bash
# 本機 PostgreSQL：記錄專案、上傳檔案的掃毒結果、安全事件、音效庫來源。
#
# 用法：scripts/db.sh <指令>
#   init      建立資料庫（data/postgres/，只在這台電腦）並啟動
#   start     啟動          stop    停止
#   status    顯示狀態       psql    開啟 SQL 命令列
#   backup    備份到 data/backups/（gzip 壓縮的 SQL，只存本機）
#
# 安全設計（金鑰與重要資料不離開這台電腦）：
#   - 不開任何網路連接埠（listen_addresses=''），只用本機的 Unix socket 連線，
#     socket 資料夾權限 700，只有本機的使用者自己能連；所以也不需要密碼。
#   - 連線設定寫在 .secrets/db.env（權限 600、不進版控）。
#   - 網頁介面只接受本機的資料庫位址，填了雲端資料庫會拒絕連線。
#   - 已經有自己的 PostgreSQL 也可以，設定 DATABASE_URL（主機必須是 localhost 或 socket 路徑）。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
D="$ROOT/data/postgres"
DATA="$D/data" RUN="$D/run" LOG="$D/server.log"
SECRETS="$ROOT/.secrets"
DBNAME="editvideo"

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }
die() { echo "錯誤：$*" >&2; exit 1; }

find_bin() {
  if command -v pg_ctl >/dev/null 2>&1; then dirname "$(command -v pg_ctl)"; return; fi
  for d in /usr/lib/postgresql/*/bin /opt/homebrew/opt/postgresql@*/bin /usr/local/opt/postgresql@*/bin \
           /Applications/Postgres.app/Contents/Versions/latest/bin; do
    [ -x "$d/pg_ctl" ] && { echo "$d"; return; }
  done
  return 1
}
BIN="$(find_bin)" || die "找不到 PostgreSQL。macOS：brew install postgresql@16；Ubuntu：sudo apt install postgresql"

# PostgreSQL 不能用 root 執行；用 root 時改用系統的 postgres 帳號
if [ "$(id -u)" -eq 0 ]; then
  id postgres >/dev/null 2>&1 || useradd -r -M -s /usr/sbin/nologin postgres
  RUNAS=(runuser -u postgres --)
  DBUSER=postgres
else
  RUNAS=()
  DBUSER="$(id -un)"
fi
pg() { ${RUNAS[@]+"${RUNAS[@]}"} "$BIN/$1" "${@:2}"; }

running() { [ -f "$DATA/postmaster.pid" ] && pg pg_ctl -D "$DATA" status >/dev/null 2>&1; }

start() {
  running && { echo "資料庫已在執行"; return; }
  pg pg_ctl -D "$DATA" -l "$LOG" -w -o "-c listen_addresses='' -c unix_socket_directories='$RUN' -c unix_socket_permissions=0700" start >/dev/null
  echo "資料庫已啟動（只用本機 socket：${RUN}，沒有開網路連接埠）"
}

write_env() {
  mkdir -p "$SECRETS"; chmod 700 "$SECRETS"
  umask 077
  printf 'DATABASE_URL=postgresql:///%s?host=%s&user=%s\n' "$DBNAME" "$RUN" "$DBUSER" > "$SECRETS/db.env"
  chmod 600 "$SECRETS/db.env"
}

cmd="${1:-}"
case "$cmd" in
  init)
    mkdir -p "$D" "$RUN"
    if [ ! -f "$DATA/PG_VERSION" ]; then
      [ -n "${RUNAS[*]:-}" ] && chown -R postgres "$D"
      chmod 700 "$D" "$RUN"
      echo "建立資料庫：$DATA"
      pg initdb -D "$DATA" -A trust -U "$DBUSER" -E UTF8 --locale=C.UTF-8 >/dev/null 2>&1 \
        || pg initdb -D "$DATA" -A trust -U "$DBUSER" -E UTF8 --no-locale >/dev/null
      # 只允許本機 socket 連線（沒有 host 規則＝網路連線一律拒絕）
      printf 'local all all trust\n' > "$DATA/pg_hba.conf.new"
      ${RUNAS[@]+"${RUNAS[@]}"} cp "$DATA/pg_hba.conf.new" "$DATA/pg_hba.conf"; rm -f "$DATA/pg_hba.conf.new"
    fi
    start
    pg psql -h "$RUN" -U "$DBUSER" -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$DBNAME'" | grep -q 1 \
      || pg createdb -h "$RUN" -U "$DBUSER" "$DBNAME"
    write_env
    "$ROOT/.venv/bin/python" "$ROOT/scripts/db.py" migrate 2>/dev/null || python3 "$ROOT/scripts/db.py" migrate
    echo "完成。連線設定：.secrets/db.env（不進版控）" ;;
  start) [ -f "$DATA/PG_VERSION" ] || die "還沒建立，請先執行 scripts/db.sh init"; start ;;
  stop) running && pg pg_ctl -D "$DATA" -m fast stop >/dev/null && echo "已停止" || echo "資料庫沒有在執行" ;;
  status)
    if running; then echo "執行中（socket：${RUN}；網路連接埠：無）"; else echo "沒有在執行"; fi
    "$ROOT/.venv/bin/python" "$ROOT/scripts/db.py" status 2>/dev/null || python3 "$ROOT/scripts/db.py" status ;;
  psql) exec ${RUNAS[@]+"${RUNAS[@]}"} "$BIN/psql" -h "$RUN" -U "$DBUSER" "$DBNAME" ;;
  backup)
    mkdir -p "$ROOT/data/backups"; chmod 700 "$ROOT/data/backups"
    f="$ROOT/data/backups/$DBNAME-$(date +%Y%m%d-%H%M%S).sql.gz"
    umask 077
    pg pg_dump -h "$RUN" -U "$DBUSER" "$DBNAME" | gzip > "$f"
    echo "已備份：$f" ;;
  *) usage ;;
esac
