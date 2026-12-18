# LAMDAN

Magyar nyelvű, SQLite-alapú tanulási alkalmazás héber források feldolgozásához. Flask és SQLAlchemy, Python 3.10+ szükséges.

## Telepítés és inicializálás

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp -n .env.example .env
python -c 'import secrets; print(secrets.token_hex(32))'
```

Új telepítésnél másold a generált értéket a projektkönyvtárban lévő `.env` fájl `SECRET_KEY=` sora után. Ha már van megfelelő `.env` fájlod, a másolás és a kulcsgenerálás kihagyható; ne írd felül a meglévő kulcsot, hogy a munkamenetek megmaradjanak. A bejelentkezési munkamenet 30 napig érvényes, és használat közben megújul. Ezután:

```bash
flask --app app:create_app init-db
flask --app app:create_app create-teacher
flask --app app:create_app run
```

Nyisd meg a http://127.0.0.1:5000 címet. A `create-teacher` interaktívan kéri a nevet, felhasználónevet és egy nem üres jelszót. Rövid jelszó is elfogadott kísérleti használathoz; nyilvános használatnál válassz erős jelszót. A `.env` titkokat tartalmaz, ezért ne oszd meg, és korlátozd az olvasási jogosultságát (például `chmod 600 .env`); a Git figyelmen kívül hagyja. A `SECRET_KEY` cseréje kijelentkezteti a felhasználókat. A beállításokat az alkalmazás induláskor olvassa be; a már megadott környezeti változók elsőbbséget élveznek. Az adatbázis alapértelmezésben az `instance/lamdan.db` fájlban jön létre; az opcionális `DATABASE_URL` is megadható a `.env` fájlban. Az `init-db` nem törli a meglévő adatokat, de nem végez sémamigrációt. Készíts rendszeres, biztonságos SQLite-mentést.

## Telefonos kezdőképernyő

Nyisd meg az alkalmazást a telefonon, majd Androidon válaszd a böngésző menüjében az „Alkalmazás telepítése” vagy „Hozzáadás a kezdőképernyőhöz” lehetőséget; iPhone-on Safariban a Megosztás → „Főképernyőhöz adás” menüpontot. A telefonról is elérhető cím és általában HTTPS szükséges; a számítógép `127.0.0.1` címe a telefonról nem érhető el. A telepített alkalmazás is internetkapcsolatot és működő kiszolgálót igényel, offline mód nincs.

### Push értesítések tanári üzenetekhez és feladatokhoz

A push értesítéseket egyszer be kell állítani az alkalmazás szerverén. Meglévő telepítés frissítése után a projektkönyvtárban:

```bash
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/flask --app app:create_app init-db
.venv/bin/flask --app app:create_app generate-vapid-keys
```

Az `init-db` a hiányzó táblát is létrehozza, meglévő adat törlése nélkül. A `generate-vapid-keys` parancs a kulcspárt a már létező `.env` fájlba menti, és meglévő kulcsot nem ír felül; csak egyszer kell futtatni. A privát VAPID-kulcs titok: a `.env` fájlról készíts védett mentést. Az opcionális `VAPID_SUBJECT` egy `mailto:` kapcsolattartási cím vagy HTTPS-URL lehet; alapértelmezésben a HTTPS-es `APP_BASE_URL`, helyi fejlesztésnél `mailto:admin@localhost`. Indítsd újra az alkalmazást, PM2 esetén például `pm2 restart lamdan`.

A tanuló a saját kezdőlapján, az **Üzenetek** résznél kapcsolhatja be és ki az értesítéseket minden eszközön külön. Böngészőengedély és HTTPS szükséges (`localhost` fejlesztéshez kivétel). iPhone/iPad esetén iOS/iPadOS 16.4 vagy újabb rendszer és a Safariból főképernyőre helyezett alkalmazás szükséges; az engedélyt a telepített alkalmazásban kell megadni. Tanári üzenet vagy új feladat kiosztásakor a rendszer a bekapcsolt eszközök push szolgáltatásának küldi el az értesítést. Az értesítés csak azt jelzi, hogy üzenet érkezett; annak tartalma, illetve az új feladat adatai az alkalmazásban olvashatók. Egy már korábban kiosztott feladat ismételt kiosztása nem küld új értesítést.

Az értesítés külső böngészős push szolgáltatáson keresztül érkezik; elérhetősége, a telefon beállításai és az energiatakarékosság befolyásolhatják a kézbesítést. Sikertelen küldéskor az üzenet és a feladat megmarad, és a tanár figyelmeztetést kap. Kilépéskor az aktuális eszköz feliratkozása megszűnik; új belépés után újra bekapcsolható. A kulcspár megváltoztatása után az eszközökön újra be kell kapcsolni az értesítéseket.

## Alapfolyamat

1. A tanár létrehoz egy tanulót, és a **csak ekkor látható**, 7 napig érvényes meghívókódot vagy QR-kódot biztonságosan átadja. Szükség esetén új meghívó kérhető; ez érvényteleníti az előzőt. Az új meghívóval meglévő fiók jelszava is megváltoztatható.
2. A tanuló a QR-t vagy linket megnyitva, illetve a belépőoldalon a kódot megadva jelszót választ, és belép. A meghívó egyszer használható.
3. A tanár forrást hoz létre és kiosztja egy tanulónak vagy csoportnak. A később csatlakozó új csoporttagok automatikusan megkapják a csoport korábbi, minden akkori tagnak kiosztott feladatait is. Egy tanuló ugyanazt a forrást egyszer kapja meg.
4. A tanuló a feladatban a héber szóra mutatva, telefonon megérintve látja a rövid jelentést. Egérkattintásra, billentyűzetes aktiválásra, hosszú érintésre vagy az előnézet **→** gombjával nyílik meg a részletes elemzés. Ott szótári szintet jelölhet, a feladatban fordítást és naplót menthet. A szintváltozások előzményként megmaradnak. A szövegben a szavak színkódoltak: zöld (folytonos alá­húzás) = már a saját szótáradban van, sárga (szaggatott) = valaki más kérésére már készült mentett elemzés, jelöletlen = még nincs elemzés. A tanár a tanuló nevére kattintva látja az eredményt, a csoport nevére kattintva a jelenlegi tagok összesítését. Kiosztáskor automatikus értesítés érkezik; a tanár külön üzenetet is küldhet.
5. A tanár a **Szóelemzések** oldalon ellenőrizheti, javíthatja vagy AI nélkül kézzel létrehozhatja az elemzéseket. Az elemzések közös gyorsítótárban vannak: minden tanár láthatja és módosíthatja őket, és minden tanuló az aktuális változatot látja.

A tanári kezdőlap **Tanulók** listájában feladatonként pipa jelzi, hogy van-e mentett fordítás, megértés vagy kérdés; a vonás a még ki nem töltött mezőt jelöli. A mező fölé mutatva vagy arra billentyűzettel lépve a mentett szöveg előnézete is megjelenik. A bejegyzések és az önértékelés a tanuló nevére kattintva, a részletes haladási riportban olvashatók.

## Opcionális AI

Állítsd be a `.env` fájlban:

```dotenv
OPENAI_API_KEY=a-saját-kulcsod
OPENAI_MODEL=gpt-4o-mini
```

Frissítéskor először hozd létre az új táblát, majd a korábbi források hiányzó rövid magyarázatait:

```bash
.venv/bin/flask --app app:create_app init-db
.venv/bin/flask --app app:create_app backfill-short-explanations
```

Indítsd újra az alkalmazást. Új forrás mentésekor az addig ismeretlen héber szavak csoportokban kerülnek az OpenAI API-hoz; a teljes szöveget és a felhasználó adatait a rendszer nem küldi el. Maguk a szavak azonban tartalmazhatnak érzékeny adatot, és egy csoport több, ugyanabban a forrásban szereplő szót is tartalmazhat. A rövid előnézet egyetlen magyar szó; a részletes elemzés továbbra is csak kérésre készül, egyetlen szóból. A szolgáltatás díjköteles lehet; használata az üzemeltető adatkezelési döntése. A szavak kontextus nélkül kerülnek elemzésre, ezért a jelentés többértelmű és téves lehet. A rövid és részletes magyarázatok külön közös gyorsítótárba kerülnek; a rövid magyarázatokat a tanári ellenőrzés nem módosítja. Kulcs vagy elérhető AI nélkül a forrás menthető, de a hiányzó rövid fordítások nem készülnek el. A tanár erről figyelmeztetést kap; a fenti második parancs később pótolja a hiányzókat, és megszakítás után újra futtatható. Ugyanez a parancs a régebbi, nem egyszavas előnézeteket is lecseréli; a már megfelelő egyszavas fordításokat megtartja.

A forrás mentése megvárja az AI-feldolgozást, amely több csoportnál hosszabb ideig tarthat. A rendszer a hiányzó vagy hibás tételeket kisebb csoportokban újrapróbálja; ezek a további AI-kérések is díjkötelesek lehetnek. Ha továbbra is marad feldolgozatlan szó, a parancs hibát és darabszámot jelez. A már elkészült fordítások minden esetben megmaradnak, az újrafuttatás csak a hiányzókkal dolgozik. A kiszolgáló és a fordított proxy időkorlátját a hosszabb feldolgozáshoz kell igazítani; időtúllépés esetén a hiányzók a fenti paranccsal pótolhatók.

## Biztonság és üzemeltetés

Fejlesztéshez a beépített szerver megfelelő, nyilvános használathoz alkalmazásszerver, HTTPS és megfelelő védelem szükséges. Állítsd az `APP_BASE_URL` értékét a tényleges, HTTPS-es külső eredetre (pl. `https://lamdan.example`), `SESSION_COOKIE_SECURE=1` értékkel. A helyi `127.0.0.1` cím más eszközön nem érhető el. A meghívó titok: ne tedd nyilvánossá a linket vagy QR-kódot. A bejelentkezési próbák korlátozása közvetlen kliens IP-jén alapul; fordított proxy mögött további, megfelelően konfigurált peremvédelmet igényel. SQLite és ez az alkalmazás kis, megbízható intézményi telepítésre készült; több gépes/nagy terhelésű telepítéshez és éles adatkezeléshez külön üzemeltetési és biztonsági felülvizsgálat szükséges.

## Telepítés szerverre: Gunicorn, PM2 és HTTPS

A LAMDAN Flask/WSGI alkalmazás, ezért az alábbi példa a WSGI-t közvetlenül kiszolgáló **Gunicornt** használja. Az Uvicorn elsősorban ASGI-kiszolgáló; itt csak külön WSGI–ASGI adapterrel lenne használható.

### 1. Előkészítés

Linuxon másold a projektet egy állandó könyvtárba, majd ebben a könyvtárban végezd el a fenti telepítést, adatbázis-inicializálást és tanári fiók létrehozását. A Gunicorn külön éles futtatási függőség:

```bash
cd /abszolut/utvonal/lamdan
.venv/bin/python -m pip install 'gunicorn>=23,<24'
```

A `.env` fájlban állítsd be a tényleges HTTPS-címet és a biztonságos sütiket:

```dotenv
APP_BASE_URL=https://lamdan.example
SESSION_COOKIE_SECURE=1
```

Az `OPENAI_API_KEY` opcionális. A korábban beállított környezeti változók felülírják a `.env` értékeit. A PM2-t és az alkalmazást ugyanazzal a dedikált, nem root felhasználóval futtasd, amely a `.env` fájlt olvashatja, az `instance/` könyvtárba pedig írhat. A `.env`, a virtuális környezet és az SQLite-adatbázis maradjon meg frissítéskor. A példában a HTTPS végzi a kliensoldali titkosítást; a Gunicorn csak a helyi gépen figyel.

### 2. Gunicorn kipróbálása

```bash
.venv/bin/gunicorn --bind 127.0.0.1:8000 --workers 1 --timeout 60 'app:create_app()'
```

Másik terminálban a kiszolgáló ellenőrizhető a `curl -I http://127.0.0.1:8000/bejelentkezes` paranccsal. A `Ctrl+C` leállítja a próbaindítást. Egy szinkron worker kis forgalmú SQLite-telepítéshez kiindulópont; egy lassú AI-kérés idejére más kérések várakozhatnak. Nagyobb párhuzamossághoz külön terhelési és adatbázis-vizsgálat szükséges.

### 3. Folyamatos futtatás PM2-vel

A Node.js és a PM2 legyen telepítve és elérhető ugyanannak a felhasználónak. A próbaindítás leállítása után, a projektkönyvtárból:

```bash
pm2 start "$PWD/.venv/bin/gunicorn" --name lamdan --cwd "$PWD" --interpreter none -- \
  --bind 127.0.0.1:8000 --workers 1 --timeout 60 'app:create_app()'
pm2 status
pm2 logs lamdan
```

Az első parancs a virtuális környezet Gunicornját indítja, nem a Flask fejlesztői szerverét. A naplónézet `Ctrl+C`-vel bezárható az alkalmazás leállítása nélkül. Indításkor a `.env` automatikusan betöltődik.

```bash
pm2 restart lamdan       # kód vagy .env módosítása után
pm2 save                 # a folyamatlista mentése
pm2 startup              # rendszerindítási utasítások megjelenítése
```

A `pm2 startup` által kiírt, az adott gépre vonatkozó jogosultságemelő parancsot külön végre kell hajtani; ezután a `pm2 save` gondoskodik a mentett folyamatlista visszaállításáról. A mentést a folyamatlista későbbi változtatása után is ismételd meg. Ha a PM2 által örökölt környezeti változók változtak, használd a `pm2 restart lamdan --update-env` parancsot; ezek továbbra is elsőbbséget élveznek a `.env`-vel szemben.

### 4. Nginx és HTTPS

Irányítsd a domain DNS-ét a szerverre, és engedélyezd kívülről a 80-as és 443-as portot. A 8000-es Gunicorn-portot ne tedd nyilvánossá. Példa egy Nginx HTTP virtuális hosztra, amelyet például a Certbot `--nginx` módja egészíthet ki TLS-sel és HTTPS-átirányítással:

```nginx
server {
    listen 80;
    server_name lamdan.example;
    access_log off;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 65s;
    }
}
```

Cseréld a domainnevet a sajátodra, majd ellenőrizd az Nginx konfigurációját (`nginx -t`) és töltsd újra. Telepített Certbottal például a `certbot --nginx -d lamdan.example` kérhet tanúsítványt; a konfiguráció ellenőrzése és a rendszerindítási beállítások módosítása rendszergazdai jogosultságot igényelhet. Ellenőrizd a tanúsítvány megújítását is. A valódi bejelentkezést csak a működő HTTPS-címen használd; a `SESSION_COOKIE_SECURE=1` miatt HTTP-n a belépési süti nem működik.

Az access logot a példa kikapcsolja, mert a meghívó URL-je titkos kódot tartalmaz. Más proxy-, alkalmazás- és hibalogok kezelésénél is védd ezeket az adatokat. Az alkalmazás alapértelmezésben nem bízik meg a továbbított kliens-IP-fejlécekben: Nginx mögött a beépített belépéskorlátozás közös proxy-IP-re vonatkozik. Nyilvános telepítésnél külön, kliensenkénti peremvédelmet kell beállítani, és számolni kell ezzel a közös alkalmazásszintű korláttal is. Az SQLite-fájlokról és a titkokról készíts rendszeres, védett mentést.

## Tesztek

`python -m pytest` (a teszteléshez a `pytest` külön telepítendő).
