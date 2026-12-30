# ของหายได้คืน

**เปิดใช้เว็บ:** <https://lostfound.siamese-duckbill.ts.net> เข้าได้เฉพาะช่วงที่ผู้ดูแลเปิดเครื่องและเปิด Tailscale Funnel ไว้

### วิธีเปิดและปิดให้คนนอกเข้าเว็บ

รันใน PowerShell บนเครื่องที่เก็บเว็บ คำสั่ง `tailscale` รันจากโฟลเดอร์ไหนก็ได้ ส่วน `docker compose` ต้องอยู่ในโฟลเดอร์โปรเจกต์ ครั้งแรกให้ตั้งค่าตามหัวข้อ [เปิดให้คนอื่นเข้าผ่าน HTTPS ฟรี](#เปิดให้คนอื่นเข้าผ่าน-https-ฟรี-nfr-12) ก่อน

| ต้องการ | คำสั่ง |
|---|---|
| **เปิด** | `tailscale funnel --bg 8000` |
| **ปิด** | `tailscale funnel --https=443 off` |
| **เช็กว่าเปิดอยู่ไหม** | `tailscale funnel status` ถ้าปิดแล้วจะขึ้นว่า `No serve config` |

ปิดทุกครั้งที่เลิกใช้ การปิดหน้าต่างหรือรีสตาร์ตเครื่องไม่ได้ปิดให้ หลังปิดแล้วเว็บยังใช้ในเครื่องนี้ได้ ถ้าจะหยุดเว็บด้วยให้รัน `docker compose stop`

หลังรีสตาร์ตเครื่อง แค่เปิด Docker Desktop แล้วรอประมาณ 1 นาที เว็บจะกลับมาทำงานเอง ยกเว้นเคยหยุดไว้ด้วย `docker compose stop` ให้รัน `docker compose up -d --wait` จากโฟลเดอร์โปรเจกต์

### วิธีเข้าหน้าล็อกอินของเจ้าหน้าที่

หน้าเว็บสำหรับผู้ใช้ไม่มีลิงก์ไปหน้านี้ ให้พิมพ์ `/admin` ต่อท้ายที่อยู่เว็บเอง แล้วเข้าสู่ระบบด้วยบัญชีเจ้าหน้าที่

| เข้าจาก | ที่อยู่ |
|---|---|
| เครื่องที่เก็บเว็บ | <http://127.0.0.1:8000/admin> |
| เครื่องอื่นหรือมือถือ (ต้องเปิด Funnel ไว้) | <https://lostfound.siamese-duckbill.ts.net/admin> |

- บัญชีเจ้าหน้าที่ใช้ได้เฉพาะหน้านี้ ส่วนบัญชีผู้ใช้ใช้ได้เฉพาะหน้า `/login/`
- ใช้สองบัญชีพร้อมกันในเบราว์เซอร์เดียวได้ หน้าที่ขึ้นต้นด้วย `/admin` หรือ `/staff/` ใช้บัญชีเจ้าหน้าที่ หน้าอื่นใช้บัญชีผู้ใช้ เปิดไว้คนละแท็บได้เลย การออกจากระบบและการหมดเวลา 30 นาทีแยกกันคนละฝั่ง
- เจ้าหน้าที่ระดับ 1 เพิ่มบัญชีเจ้าหน้าที่คนอื่นได้ที่เมนู "เจ้าหน้าที่"

## ทดลองใช้หน้าเว็บในเครื่อง

เปิด [หน้าค้นหาประกาศ](http://127.0.0.1:8000/) หลังเปิด Docker ตามข้อ 21.1 ระบบเริ่มจากฐานว่าง หน้าค้นหาจะแสดงประกาศที่เจ้าหน้าที่อนุมัติแล้วเท่านั้น

1. เปิด [ตั้งค่าเจ้าหน้าที่คนแรก](http://127.0.0.1:8000/staff/setup/) ใช้รหัสตั้งค่าที่อยู่ใน `src/media/.first-staff-key` บนเครื่องนี้ ตั้งอีเมล เบอร์โทรศัพท์ รหัสผ่าน และจุดรับคืนด้วยตนเอง หน้านี้ใช้ได้เมื่อยังไม่มีเจ้าหน้าที่เท่านั้น
2. ใช้ [หน้าเข้าสู่ระบบเจ้าหน้าที่](http://127.0.0.1:8000/admin) สำหรับตรวจประกาศ รับฝาก ตรวจคำขอ ส่งมอบ และจัดการสิทธิ์บัญชีตามระดับสิทธิ์
3. เปิดอีกแท็บสำหรับ [สมัครสมาชิก](http://127.0.0.1:8000/register/) และ [เข้าสู่ระบบผู้ใช้](http://127.0.0.1:8000/login/) ใช้บัญชีทั้งสองฝั่งพร้อมกันในเบราว์เซอร์เดียวได้
4. ลองลงประกาศ แล้วสลับไปยังฝั่งเจ้าหน้าที่เพื่ออนุมัติ หากเป็นของที่เก็บได้ต้องยืนยันรับฝากก่อน ฝั่งผู้ใช้ดูผลได้ที่ประกาศของฉัน คู่แนะนำ และไอคอนกระดิ่ง
5. หลังผู้ใช้ยื่นคำขอ ให้เจ้าหน้าที่ตรวจหลักฐานและบันทึกผล ผู้ได้รับอนุมัติจะเห็นเลขคำขอที่เมนูคำขอของฉัน เจ้าหน้าที่บันทึกการส่งมอบเมื่อคืนของจริงแล้วเท่านั้น

**ขอบเขตการทดสอบ** ค่า `LOCAL_VERIFICATION=1` ใน Compose จำลองลิงก์ยืนยันอีเมลและรหัส OTP ในหน้าทดสอบของผู้สมัคร ใช้ข้อมูลทดสอบส่วนตัวเท่านั้น ช่องทางที่ตั้งค่าตามหัวข้อ "ส่งอีเมลและ SMS จริง" จะส่งจริงและไม่แสดงรหัสบนหน้าเว็บ การแจ้งเตือนภายในเว็บคำนวณจากข้อมูลล่าสุดเมื่อเปิดหน้าหรือรีเฟรช สถานะการอ่านและการเข้าสู่ระบบเป็นรายเซสชัน หากสร้างคอนเทนเนอร์ web ใหม่ต้องเข้าสู่ระบบอีกครั้ง

### ประกาศตัวอย่างสำหรับนำเสนอ

มี 42 ประกาศใน `src/lost_found/demo_posts/` คือของที่เก็บได้ 40 ชิ้นไม่ซ้ำกันจากเจ้าหน้าที่ และของหาย 2 ชิ้นจากผู้ใช้ 1 คน ชิ้นหนึ่งตรงกับของที่เก็บได้ อีกชิ้นไม่มีคู่ รันจากโฟลเดอร์โปรเจกต์ โดยใส่รหัสเจ้าหน้าที่ระดับ 1 (`staff_id`) และรหัสผู้ใช้ (`user_id`) ที่ยืนยันอีเมลกับเบอร์แล้ว

| ต้องการ | คำสั่ง |
|---|---|
| **ใส่** | `docker compose exec web python manage.py demo_posts add --staff รหัสเจ้าหน้าที่ --member รหัสผู้ใช้` |
| **ลบ** | `docker compose exec web python manage.py demo_posts remove` |

คำสั่งลบจะลบเฉพาะประกาศตัวอย่าง และเก็บชิ้นที่มีคำขอ การแจ้งพบ หรือการส่งมอบไว้

### ส่งอีเมลและ SMS จริง

เพิ่มบรรทัดเหล่านี้ใน `.env` แล้วใส่ค่าของตนเอง ห้ามส่งค่าในแชตหรือ commit ตั้งทีละช่องทางได้ ช่องทางที่ยังไม่ตั้งจะจำลองบนหน้าเว็บเหมือนเดิม

```dotenv
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=
SMS_API_KEY=
SMS_API_SECRET=
SMS_SENDER=
```

- **อีเมล (Gmail):** เปิดการยืนยันแบบ 2 ขั้นตอนของบัญชี Google แล้วสร้างรหัสผ่านสำหรับแอปที่ [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) ใส่อีเมลใน `EMAIL_HOST_USER` และรหัส 16 ตัวใน `EMAIL_HOST_PASSWORD` ห้ามใช้รหัสผ่านปกติของบัญชี หากใช้ผู้ให้บริการอื่นที่รองรับ STARTTLS พอร์ต 587 และใช้อีเมลเป็นชื่อผู้ใช้ ให้เพิ่ม `EMAIL_HOST`
- **SMS (ThaiBulkSMS):** สมัครแล้วสร้าง API Key และ API Secret ที่เมนู Settings > API Key ใส่ชื่อผู้ส่งที่บัญชีใช้ได้ใน `SMS_SENDER` ให้ตรงทุกตัวอักษร ถ้าเว้นไว้จะใช้ `SMS.` บัญชีทดลองส่งได้เฉพาะเบอร์ที่ใช้สมัคร
- รัน `docker compose up -d` เพื่อรับค่าใหม่ แล้วสมัครสมาชิกด้วยอีเมลและเบอร์ของตนเอง ถ้าส่งไม่สำเร็จให้ดูสาเหตุด้วย `docker compose logs web --tail 20` ใน log มีลิงก์ยืนยันที่เพิ่งเปิด (ใช้ได้ 5 นาที) อย่าส่งต่อให้ผู้อื่น
- ระหว่างรันในเครื่อง ลิงก์ในอีเมลเป็น `127.0.0.1` จึงต้องเปิดบนคอมพิวเตอร์เครื่องนี้ เปิดจากโทรศัพท์ไม่ได้
- ลิงก์ "ลืมรหัสผ่าน?" ของผู้ใช้ส่งทางอีเมลอย่างเดียว ใช้ได้ 5 นาทีและครั้งเดียว ขอได้ทุก 1 นาที ไม่เกิน 5 ครั้งต่อชั่วโมงต่อบัญชี บัญชีเจ้าหน้าที่ยังไม่มีระบบนี้
- ขอรหัสใหม่ได้ทุก 1 นาที ไม่เกิน 5 ครั้งต่อชั่วโมงต่อบัญชี และ 30 ครั้งต่อชั่วโมงต่อเครือข่าย ตัวนับอยู่ในหน่วยความจำของ web หากเปิดหลายโปรเซสต้องใช้แคชร่วมกัน

**ไฟล์ในเครื่อง** รูปประกาศและรูปหลักฐานอยู่ใน `src/media/` ซึ่งถูกกันออกจาก Git และ Docker image ไฟล์รูปเปิดผ่าน Django ที่ตรวจสิทธิ์ก่อนเสมอ อย่าเปิดโฟลเดอร์นี้ให้เข้าถึงผ่านเว็บโดยตรง อย่าส่งรหัสตั้งค่า รหัสผ่าน หรือไฟล์หลักฐานให้ผู้อื่น

เมื่อติดตั้งใหม่บนเครื่องอื่นและยังไม่มีเจ้าหน้าที่ ให้สร้างรหัสตั้งค่าเฉพาะเครื่องด้วย PowerShell จากโฟลเดอร์โครงการครั้งเดียว

```powershell
$folder = [IO.Directory]::CreateDirectory((Join-Path $PWD 'src\media'))
$keyFile = Join-Path $folder.FullName '.first-staff-key'
if (-not (Test-Path -LiteralPath $keyFile)) {
    [IO.File]::WriteAllText($keyFile, [Guid]::NewGuid().ToString('N'))
}
```

หน้าเว็บใช้ Django, Bootstrap และภาพประกอบจากแบบ UI-Design เมนูจะปรับตามประเภทบัญชีและขนาดหน้าจอ ดูเส้นทางทั้งหมดได้ที่ `src/lost_found/urls.py` และชุดทดสอบหน้าเว็บที่ `src/lost_found/test_web.py`

## 21.1 รัน Django กับ MySQL บน Docker

ขั้นนี้ทดสอบว่าเว็บเชื่อมต่อฐานข้อมูลได้ ก่อนเริ่มพัฒนาฟีเจอร์ P1–P6 เปิดโฟลเดอร์ `Lost-and-found-web-app` ใน VS Code แล้วเปิด Terminal ที่มีไฟล์ `compose.yaml` อยู่

### 1. เริ่มทำงาน

เปิด Docker Desktop แล้วรันคำสั่งต่อไปนี้ใน PowerShell กรณีเพิ่งรับโค้ดจากเพื่อนและยังไม่มีไฟล์ `.env` ให้สร้างไฟล์ตามหัวข้อท้ายหน้านี้ก่อน

```powershell
docker compose up -d --build --wait
docker compose exec web python manage.py migrate
```

คำสั่งนี้สร้างอิมเมจเว็บและเปิดสองบริการในกลุ่ม `lost-and-found-web-app` ครั้งถัดไปที่เปิด Docker Desktop ทั้งสองบริการจะเปิดเอง ถ้าเคยหยุดไว้ด้วย `docker compose stop` ให้รัน `docker compose up -d --wait`

| บริการ | หน้าที่ | ที่อยู่ |
|---|---|---|
| web | รัน Django และแสดงหน้าค้นหาประกาศ | http://127.0.0.1:8000/ |
| db | รัน MySQL 8.4 เก็บข้อมูลในฐาน `lost_and_found` | `db:3306` ภายใน Docker |

Django ติดต่อ MySQL ผ่าน `db:3306` ภายใน Docker ส่วน MySQL Workbench บน Windows ใช้ `127.0.0.1:3307` บนเครื่องนี้ ทั้งสองทางเข้าถึงฐานข้อมูลเดียวกันใน Docker volume ชื่อ `lost-and-found-web-app_mysql_data`

### 2. ตรวจผล

```powershell
docker compose ps
```

ตรวจว่า `web` และ `db` แสดงสถานะ `healthy` แล้วเปิด [หน้าตรวจสอบระบบ](http://127.0.0.1:8000/status/) ควรเห็น **เชื่อมต่อฐานข้อมูลแล้ว** ทุกครั้งที่เปิดหน้านี้ Django ส่งคำสั่ง `SELECT 1` ผ่าน mysqlclient ไปยัง MySQL

ถ้าต้องการตรวจฐานข้อมูลจากภายในโปรเจกต์โดยตรง ใช้คำสั่งนี้

```powershell
docker compose exec db mysql -u lost_app -p lost_and_found
```

กรอกรหัสจากค่า `MYSQL_PASSWORD` ในไฟล์ `.env` ของเครื่องตนเอง แล้วลองพิมพ์ `SELECT DATABASE(), VERSION();` ในหน้าจอ MySQL พิมพ์ `exit` เพื่อกลับไป PowerShell

ถ้าบริการยังไม่พร้อม ให้ตรวจบันทึกการทำงาน

```powershell
docker compose logs --tail 30 web db
```

### 3. หยุดเมื่อเลิกทำงาน

```powershell
docker compose stop
```

คำสั่งนี้เก็บข้อมูลเดิมไว้ และเว็บจะไม่เปิดเองจนกว่าจะรัน `docker compose up -d --wait` หลีกเลี่ยงการลบ volume เพราะจะสูญเสียข้อมูลที่เก็บไว้

### สำหรับเครื่องใหม่ที่ยังไม่มี .env

สร้างรหัสเฉพาะเครื่องผ่าน Python ใน Docker จากโฟลเดอร์โครงการ

```powershell
docker run --rm --mount "type=bind,source=$PWD,target=/project" -w /project python:3.12-slim-bookworm python init_env.py
```

สคริปต์สร้าง `.env` จาก `.env.example` เพียงครั้งเดียว เก็บ `.env` ไว้ในเครื่องและอย่าอัปโหลดขึ้น GitHub ถ้ามีฐานข้อมูลเดิมอยู่แล้วให้ใช้ค่ารหัสผ่านเดิมที่สร้างพร้อมฐานข้อมูล

### ไฟล์หลักของขั้นนี้

- `compose.yaml` กำหนดชื่อโปรเจกต์ บริการ พอร์ต และ volume
- `Dockerfile` กับ `requirements.txt` สร้างสภาพแวดล้อม Python และติดตั้งไลบรารี
- `src/config/settings.py` ตั้งค่าฐานข้อมูล ภาษาไทย และเขตเวลา
- `src/config/views.py` กับ `src/templates/home.html` ตรวจการเชื่อมต่อและแสดงผลบนเว็บ

### ปิดและเปิด DEBUG

ค่าเริ่มต้นปิด `DEBUG` ผู้ใช้จะเห็นหน้าแจ้งข้อผิดพลาดภาษาไทย ส่วนสาเหตุจริงดูได้ด้วย `docker compose logs web --tail 40`

ระหว่างแก้โค้ด ให้เพิ่ม `DJANGO_DEBUG=1` ใน `.env` แล้วรัน `docker compose up -d` จะเห็นรายละเอียดข้อผิดพลาดบนหน้าเว็บ และไฟล์ CSS หรือ JavaScript ที่แก้จะเปลี่ยนทันที ถ้าปิด `DEBUG` อยู่ ต้องรัน `docker compose restart web` หลังแก้ไฟล์เหล่านี้ ห้ามเปิดเมื่อให้คนอื่นใช้เว็บ

ชุดนี้ใช้พัฒนาบนเครื่องตนเองด้วย Django runserver ดูรายละเอียดตารางและการทดสอบได้ที่ข้อ 21.3

### เปิดให้คนอื่นเข้าผ่าน HTTPS ฟรี (NFR-1.2)

ใช้ Tailscale Funnel เว็บยังรันบนเครื่องนี้ ต้องเปิดเครื่องและ Docker ไว้ตลอดเวลาที่ให้คนอื่นใช้

1. ติดตั้ง Tailscale แล้วเข้าสู่ระบบ ที่หน้า [DNS](https://console.tailscale.com/admin/dns) เปิด MagicDNS และ HTTPS Certificates
2. เพิ่ม `PUBLIC_HOST=` ตามด้วยชื่อเต็มของเครื่อง เช่น `lostfound.example.ts.net` ใน `.env` แล้วรัน `docker compose up -d --build --wait`
3. รัน `tailscale funnel --bg 8000` ครั้งแรกจะมีลิงก์ให้กดอนุญาต แล้วเปิดเว็บด้วยที่อยู่ `https://` ที่แสดง วิธีปิดอยู่ที่ [บนสุดของหน้านี้](#วิธีเปิดและปิดให้คนนอกเข้าเว็บ)

เมื่อมี `PUBLIC_HOST` เว็บจะใช้ Gunicorn แทน runserver ส่งคุกกี้ผ่าน HTTPS เท่านั้น ปิด `DEBUG` และการแสดงรหัส OTP บนหน้าเว็บเสมอ และนับโควตาตามที่อยู่จริงของผู้ใช้ จึงต้องตั้งค่าอีเมลและ SMS จริงให้ครบก่อน แก้โค้ดแล้วต้องรัน `docker compose restart web` ถ้าลบค่านี้ออกแล้วรัน `docker compose up -d` เว็บจะกลับเป็นแบบใช้ในเครื่อง

ห้ามรัน `tailscale funnel` โดยไม่ตั้ง `PUBLIC_HOST` ก่อนเปิดให้ตรวจว่าบัญชีเจ้าหน้าที่ทุกบัญชีใช้รหัสผ่านที่เดายาก SMS ทุกข้อความเสียเครดิต ชื่อเครื่องจะอยู่ในทะเบียนใบรับรองสาธารณะ

## 21.2 เปิดฐานข้อมูลใน MySQL Workbench

เปิด Docker Desktop แล้วตรวจว่า `docker compose ps` แสดงสถานะ `healthy` จากนั้นเปิด MySQL Workbench และเลือก **Lost-and-found-web-app** หากใช้งานเครื่องใหม่ ให้กด **+** ข้าง MySQL Connections แล้วตั้งค่าตามตาราง

| ช่อง | ค่า |
|---|---|
| Connection Name | Lost-and-found-web-app |
| Connection Method | Standard (TCP/IP) |
| Hostname | 127.0.0.1 |
| Port | 3307 |
| Username | lost_app |
| Default Schema | lost_and_found |

เมื่อโปรแกรมถามรหัสผ่าน ให้ใช้ค่า `MYSQL_PASSWORD` จาก `.env` ของโปรเจกต์ เก็บรหัสไว้ในเครื่อง ไม่ต้องส่งในแชตหรือแนบภาพหน้าจอที่มีรหัส

เปิดแท็บ SQL แล้วลองรัน

```sql
SELECT DATABASE(), VERSION(), CURRENT_USER();
```

ชื่อฐานข้อมูลควรเป็น `lost_and_found` และบัญชีที่ใช้งานคือ `lost_app` หลังรัน migration จะเห็น 7 ตารางของระบบกับ `django_migrations`

### เลือกการเชื่อมต่อบนเครื่องที่ตั้งค่าไว้

| ชื่อใน Workbench | ที่อยู่บน Windows | บัญชี | รหัสที่ใช้ |
|---|---|---|---|
| **Lost-and-found-web-app** | `127.0.0.1:3307` | `lost_app` | ค่า `MYSQL_PASSWORD` ในไฟล์ `.env` ของโปรเจกต์ |
| Local instance MySQL80 | `localhost:3303` | `root` | รหัสที่ตั้งให้ MySQL 8.0 บน Windows |
| Local instance MYSQL92 | `localhost:3306` | `root` | รหัสที่ตั้งให้ MySQL 9.2 บน Windows |

ทั้งสามรายการเก็บข้อมูลแยกกัน หากต้องการดูตารางของ Django ให้เลือก **Lost-and-found-web-app** จากนั้นเปิดแท็บ **Schemas** แล้วขยาย **lost_and_found → Tables** เปิดไฟล์ `check-connection.sql` ในการเชื่อมต่อนี้เพื่อตรวจชื่อฐานข้อมูล รุ่นของเซิร์ฟเวอร์ บัญชี และรายชื่อตาราง

หลังเปิดเครื่องใหม่ MySQL80 จะเริ่มอัตโนมัติ ส่วน MYSQL92 ตั้งให้เริ่มด้วยตนเอง หากต้องการใช้รุ่น 9.2 ให้เปิด `services.msc` เลือก **MYSQL92** แล้วกด **Start** การรันโปรเจกต์ใช้เฉพาะ Docker Desktop และคำสั่งในหัวข้อ 1

หาก Workbench ยังใช้รหัสเดิมหลังสร้างฐานใหม่ ให้คลิกขวาที่การเชื่อมต่อที่ต้องการ เลือก **Edit Connection** แล้วใช้ **Store in Vault…** เพื่ออัปเดตรหัสของรายการนั้น จากนั้นกด **Test Connection**

## 21.3 ฐานข้อมูล P1–P6 หลัง Normalization

โครงสร้างยึดตาม [ตารางหลัง Normalization ในเอกสารโครงงาน](https://docs.google.com/document/d/1Yz_eGuMObV4O7A1yq8SMUYM-GcaPD4-WHtK8sW9PeIk/edit?tab=t.m6g8cvfsxkgi) 6 ตาราง และเพิ่ม `CHAT_MESSAGE` สำหรับแชตกับแอดมิน รวม 7 ตาราง 75 คอลัมน์ คีย์หลัก 7 จุด และคีย์นอก 18 จุด ตาราง `django_migrations` เก็บประวัติการปรับโครงสร้างของ Django แยกจาก 7 ตารางนี้

| กระบวนการ | ตาราง | คีย์หลัก | คอลัมน์ | ข้อมูลที่จัดเก็บ |
|---|---|---|---:|---|
| P1 | `ACCOUNT` | `user_id` | 8 | บัญชีผู้ใช้ทั่วไปและสถานะยืนยันอีเมลกับโทรศัพท์ |
| P1 | `STAFF` | `staff_id` | 9 | บัญชีเจ้าหน้าที่ ระดับสิทธิ์ 1–3 จุดรับคืน และสถานะใช้งาน |
| P2–P4 | `POST` | `post_id` | 20 | ประกาศ ข้อมูลส่วนตัว ผลตรวจ และการรับฝาก |
| P4 | `FOUND_REPORT` | `report_id` | 12 | การแจ้งพบผ่านประกาศของหายและการรับฝาก |
| P5 | `CLAIM` | `claim_id` | 14 | ผู้ขอรับคืน ที่มาของคำขอ หลักฐาน ผลตรวจ และผลตัดสิน |
| P6 | `HANDOVER` | `handover_id` | 6 | คำขอที่ส่งมอบ เวลา จุดรับคืน เจ้าหน้าที่ และประกาศของหายที่จับคู่เพิ่มเติมถ้ามี |
| แชต | `CHAT_MESSAGE` | `message_id` | 6 | ผู้ใช้เจ้าของแชต เจ้าหน้าที่ที่ตอบ ข้อความ เวลาส่ง และเวลาที่อ่าน |

- รหัสใช้ `INT AUTO_INCREMENT` ตามพจนานุกรมข้อมูล ตัวอย่าง `U001` หรือ `H001` ในรายงานเป็นรูปแบบสำหรับแสดงผล เลขในฐานข้อมูลเป็นจำนวนเต็ม
- บัญชีทั่วไปและบัญชีเจ้าหน้าที่แยกกันตาม BR-1.8 อีเมลและเบอร์โทรศัพท์ต้องไม่ซ้ำภายในแต่ละตาราง เมื่อสร้างบัญชีผ่าน Django ให้เรียก `set_password()` ก่อนบันทึก เก็บเฉพาะค่าแฮช ขั้นนี้ยังไม่สร้างบัญชีเจ้าหน้าที่หรือข้อมูลตัวอย่าง
- P3 ใช้ `Post.objects.public_details()` เพื่ออ่านเฉพาะคอลัมน์สาธารณะของประกาศที่เผยแพร่ P4 ใช้ `Post.objects.published()` สำหรับนำไปจับคู่ จึงไม่ต้องเก็บผลค้นหาหรือคะแนนซ้ำ
- ประกาศต้องมีผู้ลงเพียงคนเดียว ระบุ `author_user_id` หรือ `author_staff_id` อย่างใดอย่างหนึ่ง คำขอรับคืนต้องมี `found_post_id` หรือ `report_id` เพียงค่าเดียว MySQL อนุญาตให้มีหลายคำขอ แต่อนุมัติได้ครั้งเดียวต่อแหล่งที่มา
- `HANDOVER.claim_id` เป็น FK แบบ UNIQUE ผู้รับดูจาก `CLAIM.claimant_id` เมื่อยื่นผ่านรายการแจ้งพบ ให้อ่านประกาศของหายผ่าน `CLAIM.report_id → FOUND_REPORT.lost_post_id` ส่วน `HANDOVER.lost_post_id` ใช้เมื่อยื่นผ่านประกาศเก็บของได้และยืนยันว่ามีประกาศของหายอีกใบตรงกัน
- ให้บันทึกผ่าน Model ของ Django เพื่อให้ตรวจสิทธิ์ผู้ดำเนินการ เงื่อนไขข้ามตาราง และการส่งมอบพร้อมปิดรายการในธุรกรรมเดียวตาม BR-6.10–6.13 การเขียน SQL โดยตรงหรือใช้ `bulk_create()` และ `update()` จะข้าม `save()` และยังอยู่ภายใต้ข้อจำกัดที่ MySQL บังคับเอง

### สร้างตารางในเครื่องใหม่หรือตรวจหลังรับโค้ด

เมื่อเปิด Docker แล้ว ให้ใช้คำสั่งต่อไปนี้จากโฟลเดอร์โปรเจกต์

```powershell
docker compose exec web python manage.py migrate
docker compose exec web python manage.py showmigrations lost_found
docker compose exec web python manage.py check --database default
```

เมื่อเห็น `[X] 0001_initial` และ `[X] 0002_chat_message` ให้กดปุ่มรีเฟรชที่ **Schemas** ใน Workbench แล้วขยาย **lost_and_found → Tables** สามารถเปิด `check-connection.sql` เพื่อตรวจจำนวนคอลัมน์และคีย์นอกโดยไม่แก้ข้อมูล

### ทดสอบกับ MySQL แยกจากฐานโปรเจกต์

สร้างอิมเมจเว็บตามข้อ 21.1 ก่อน คำสั่งด้านล่างใช้ชื่อโปรเจกต์ทดสอบและรหัสชั่วคราวใหม่ทุกครั้ง MySQL ทดสอบเก็บข้อมูลในหน่วยความจำ ใช้เครือข่ายภายในแยกต่างหาก และไม่เปิดพอร์ตบนเครื่อง

```powershell
$ErrorActionPreference = "Stop"
$env:TEST_DB_PASSWORD = [guid]::NewGuid().ToString("N")
$testProject = "lost-and-found-web-app-tests-" + [guid]::NewGuid().ToString("N").Substring(0,8)
try {
  docker compose -f compose.test.yaml -p $testProject run -T --rm tests
  $testResult = $LASTEXITCODE
} finally {
  docker compose -f compose.test.yaml -p $testProject down
  Remove-Item Env:\TEST_DB_PASSWORD
}
if ($testResult -ne 0) { throw "Database tests failed" }
```

### ทดสอบด้วยเบราว์เซอร์จริง (Playwright)

เทสต์ใน `src/e2e/browser_flows.py` เปิดเบราว์เซอร์แล้วกดใช้งานเว็บแบบผู้ใช้ เช่น ลงประกาศจนคืนของสำเร็จ แชต และการแสดงผลที่จอกว้าง 320px ใช้ฐานข้อมูลชั่วคราวและไม่ส่งอีเมลหรือ SMS จริง ครั้งแรกจะดาวน์โหลดเบราว์เซอร์ จึงใช้เวลาหลายนาทีและพื้นที่หลาย GB

```powershell
$env:TEST_DB_PASSWORD = [guid]::NewGuid().ToString("N")
$testProject = "lost-and-found-e2e-" + [guid]::NewGuid().ToString("N").Substring(0,8)
try {
  foreach ($browser in "chromium", "firefox", "webkit") {
    $env:BROWSER = $browser
    docker compose -f compose.test.yaml -p $testProject run -T --rm e2e
    if ($LASTEXITCODE -ne 0) { Write-Warning "$browser ไม่ผ่าน ดูภาพหน้าจอใน e2e-results" }
  }
} finally {
  docker compose -f compose.test.yaml -p $testProject down
  Remove-Item Env:\TEST_DB_PASSWORD, Env:\BROWSER
}
```

`chromium` ใช้แทน Chrome และ Edge, `webkit` ใช้แทน Safari (NFR-5.3) แต่ไม่ใช่ตัวโปรแกรมจริง ก่อนส่งงานควรเปิดดูใน Safari จริงด้วย ถ้าเทสต์ไม่ผ่าน ภาพหน้าจอตอนนั้นจะอยู่ใน `e2e-results\`

ไฟล์หลักอยู่ใน `src/lost_found/` ได้แก่ `models.py`, `migrations/0001_initial.py`, `migrations/0002_chat_message.py`, `migrations/0003_post_self_found.py` และ `tests.py` คำสั่ง `migrate` นำโครงสร้างที่กำหนดไว้แล้วไปใช้ ไม่ต้องสร้างตารางซ้ำด้วยมือใน Workbench

## สำรองและกู้คืนข้อมูล (NFR-4.9, NFR-4.10)

เปิด Docker Desktop แล้วรันใน PowerShell จากโฟลเดอร์โปรเจกต์

| ต้องการ | คำสั่ง |
|---|---|
| สำรองข้อมูล เว็บใช้งานต่อได้ | `powershell -ExecutionPolicy Bypass -File .\backup.ps1` |
| ลองกู้คืนชุดล่าสุดในฐานทดสอบชั่วคราว ไม่แตะข้อมูลจริง | `powershell -ExecutionPolicy Bypass -File .\restore.ps1` |
| กู้คืนทับข้อมูลจริง ต้องพิมพ์ `RESTORE` เพื่อยืนยัน | `powershell -ExecutionPolicy Bypass -File .\restore.ps1 -Live` |

- แต่ละชุดอยู่ใน `backups\<วันที่_เวลา>\` มีฐานข้อมูล รูปประกาศ รูปหลักฐาน และ `manifest.json` สำหรับตรวจว่าไฟล์ไม่เสีย เก็บ 14 ชุดล่าสุด เปลี่ยนได้ด้วย `-Keep`
- เลือกชุดเองด้วย `-From <โฟลเดอร์>` ก่อนกู้คืนจริง ระบบเก็บข้อมูลปัจจุบันไว้ใน `backups\before-restore\` ให้ก่อน และทุกคนต้องเข้าสู่ระบบใหม่หลังกู้คืน
- **ชุดสำรองมีข้อมูลส่วนตัวและไม่ได้เข้ารหัส** ห้าม commit (กันไว้ใน `.gitignore` แล้ว) และห้ามส่งต่อ ควรเก็บอีกชุดไว้นอกเครื่องนี้ เช่น `-To E:\backups` เพราะถ้าดิสก์เสีย ชุดในเครื่องจะหายไปด้วย
- ชุดสำรองไม่มี `.env` และรหัสตั้งค่าเจ้าหน้าที่คนแรก ให้เก็บ `.env` แยกไว้ในที่ปลอดภัย

### ตั้งให้สำรองทุกวันเวลา 12:00 น.

รันครั้งเดียวจากโฟลเดอร์โปรเจกต์ ต้องเปิดเครื่อง เข้าสู่ระบบ Windows และเปิด Docker Desktop ไว้ ถ้าพลาดเวลาจะรันเมื่อเปิดเครื่อง และถ้าไม่สำเร็จจะลองใหม่ทุก 30 นาที ไม่เกิน 3 ครั้ง

```powershell
$action = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PWD\backup.ps1`""
$trigger = New-ScheduledTaskTrigger -Daily -At 12:00
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName 'Lost-and-found backup' -Action $action -Trigger $trigger -Settings $settings
```

ดูผลครั้งล่าสุดด้วย `Get-ScheduledTaskInfo 'Lost-and-found backup'` ค่า `LastTaskResult` เป็น 0 คือสำเร็จ ยกเลิกด้วย `Unregister-ScheduledTask 'Lost-and-found backup'`
