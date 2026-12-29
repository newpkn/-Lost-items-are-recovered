<#
กู้คืนจากชุดสำรอง (NFR-4.10)
  .\restore.ps1                  ลองกู้คืนชุดล่าสุดในฐานทดสอบชั่วคราว ไม่แตะข้อมูลจริง
  .\restore.ps1 -From <โฟลเดอร์>   เลือกชุดสำรองเอง
  .\restore.ps1 -Live            กู้คืนทับข้อมูลจริง ต้องพิมพ์ RESTORE เพื่อยืนยัน
ก่อนกู้คืนจริง ระบบสำรองข้อมูลปัจจุบันไว้ใน backups\before-restore\ ก่อน ถ้าฐานเดิมเสียจนสำรองไม่ได้ ใช้ -SkipSafetyBackup
#>
param([string]$From, [switch]$Live, [switch]$SkipSafetyBackup, [switch]$Yes)
$ErrorActionPreference = 'Stop'

function Assert-Native([string]$Step) { if ($LASTEXITCODE -ne 0) { throw "กู้คืนไม่สำเร็จ: $Step" } }

$root = Join-Path $PSScriptRoot 'backups'
if (-not $From) {
    $latest = Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^\d{4}-\d\d-\d\d_\d{6}$' } | Sort-Object Name | Select-Object -Last 1
    if (-not $latest) { throw 'ยังไม่มีชุดสำรอง ให้รัน .\backup.ps1 ก่อน' }
    $From = $latest.FullName
}
$From = (Resolve-Path -LiteralPath $From).ProviderPath
$manifest = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $From 'manifest.json') | ConvertFrom-Json
foreach ($file in 'database.sql.gz', 'pictures.tar') {
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $From $file)).Hash
    if ($hash -ne $manifest.sha256.$file) { throw "ไฟล์ $file ในชุดสำรองเสียหาย ให้ใช้ชุดอื่น" }
}
Write-Host "ชุดสำรอง: $From"

$started = $false
$clock = [Diagnostics.Stopwatch]::StartNew()
Push-Location $PSScriptRoot
try {
    if ($Live) {
        if (-not $Yes -and (Read-Host 'ข้อมูลปัจจุบันจะถูกแทนที่ด้วยชุดสำรองนี้ พิมพ์ RESTORE เพื่อยืนยัน') -cne 'RESTORE') { throw 'ยกเลิกแล้ว ไม่มีการเปลี่ยนแปลง' }
        docker compose up -d --wait db
        Assert-Native 'เปิดฐานข้อมูลไม่ได้'
        docker compose stop web
        Assert-Native 'หยุดเว็บ'
        if (-not $SkipSafetyBackup) {
            try { & (Join-Path $PSScriptRoot 'backup.ps1') -To (Join-Path $root 'before-restore') }
            catch { docker compose start web; throw "$_ (ยังไม่ได้เปลี่ยนข้อมูลใดๆ)" }
        }
        $started = $true
        docker compose cp (Join-Path $From 'database.sql.gz') db:/tmp/restore.sql.gz
        Assert-Native 'คัดลอกไฟล์ฐานข้อมูล'
        # Start from an empty database, or tables newer than the backup would stay and block migrate.
        docker compose exec -T db sh -c ('export MYSQL_PWD=$MYSQL_PASSWORD; gzip -t /tmp/restore.sql.gz ' +
            '&& mysql -u $MYSQL_USER -e ''DROP DATABASE IF EXISTS ''$MYSQL_DATABASE''; CREATE DATABASE ''$MYSQL_DATABASE ' +
            '&& gunzip -c /tmp/restore.sql.gz | mysql -u $MYSQL_USER --default-character-set=utf8mb4 $MYSQL_DATABASE; r=$?; rm -f /tmp/restore.sql.gz; exit $r')
        Assert-Native 'นำเข้าฐานข้อมูล'
        docker compose run --rm --no-deps -T -v "${From}:/backup:ro" web tar -xf /backup/pictures.tar -C media
        Assert-Native 'คืนรูป'
        # A new container also ends every session: account numbers may now belong to someone else.
        docker compose up -d --wait --force-recreate --no-deps web
        Assert-Native 'เปิดเว็บ'
        docker compose exec -T web python manage.py migrate --noinput
        Assert-Native 'ปรับโครงสร้างฐานข้อมูล'
        docker compose run --rm --no-deps -T -v "${From}:/backup:ro" web python manage.py check_restore /backup/manifest.json media
        Assert-Native 'ผลตรวจหลังกู้คืนไม่ตรงกับชุดสำรอง'
        Write-Host ('กู้คืนข้อมูลจริงเสร็จใน {0:N0} วินาที ทุกคนต้องเข้าสู่ระบบใหม่' -f $clock.Elapsed.TotalSeconds)
    } else {
        $id = [guid]::NewGuid().ToString('N')
        $env:TEST_DB_PASSWORD = $id
        $test = 'compose', '-f', 'compose.test.yaml', '-p', ('lost-and-found-restore-' + $id.Substring(0, 8))
        try {
            docker @test up -d --wait test-db
            Assert-Native 'เปิดฐานทดสอบไม่ได้ ตรวจว่าเปิด Docker Desktop แล้ว'
            docker @test cp (Join-Path $From 'database.sql.gz') test-db:/tmp/restore.sql.gz
            Assert-Native 'คัดลอกไฟล์ฐานข้อมูล'
            docker @test exec -T test-db sh -c ('export MYSQL_PWD=$MYSQL_ROOT_PASSWORD; gzip -t /tmp/restore.sql.gz ' +
                '&& gunzip -c /tmp/restore.sql.gz | mysql -u root --default-character-set=utf8mb4 $MYSQL_DATABASE')
            Assert-Native 'นำเข้าฐานข้อมูล'
            docker @test run --rm -T -v "${From}:/backup:ro" tests sh -c 'mkdir /tmp/media && tar -xf /backup/pictures.tar -C /tmp/media && python manage.py migrate --noinput && python manage.py check_restore /backup/manifest.json /tmp/media'
            Assert-Native 'ผลตรวจหลังกู้คืนไม่ตรงกับชุดสำรอง'
            Write-Host ('ลองกู้คืนผ่าน ใช้เวลา {0:N0} วินาที ข้อมูลจริงไม่เปลี่ยน' -f $clock.Elapsed.TotalSeconds)
        } finally {
            docker @test down
            Remove-Item Env:\TEST_DB_PASSWORD
        }
    }
} catch {
    if ($started) { Write-Host 'กู้คืนค้างกลางทาง ข้อมูลอาจไม่ครบและเว็บอาจหยุดอยู่ ให้รันอีกครั้งพร้อม -SkipSafetyBackup หรือเลือกชุดใน backups\before-restore ด้วย -From' }
    throw
} finally { Pop-Location }
