# Sistemi për Menaxhimin e Ankesave dhe Kërkesave të Klientit

## Përshkrimi i projektit

Ky projekt është një aplikacion web që ndihmon organizatat të menaxhojnë ankesat dhe kërkesat e klientëve në një vend të vetëm. Në vend që ankesat të regjistrohen përmes telefonatave, email-eve ose shënimeve të shkëputura, klientët mund t'i paraqesin ato në sistem, ndërsa stafi mund t'i shqyrtojë, përgjigjet dhe gjurmojë deri në përfundim.

Qëllimi kryesor është të krijohet një proces i qartë, i organizuar dhe i transparentshëm: çdo ankesë ka një identifikues unik, një status aktual, një kategori dhe një histori të ndryshimeve.

## Si funksionon sistemi

Klienti krijon një llogari dhe regjistron një ankesë duke dhënë titullin, përshkrimin, kategorinë, urgjencën dhe, nëse është e nevojshme, dokumente shtesë. Pas regjistrimit, sistemi krijon një kod unik ndjekjeje që klienti mund ta përdorë për të parë progresin pa hyrje në llogari.

Administratori sheh ankesat në panelin e menaxhimit dhe mund t'i:

- caktojë një ankesë një anëtari të stafit;
- ndryshojë statusin e ankesës;
- vendosë afatin e trajtimit;
- shtojë përgjigje dhe komente;
- bashkëngjitë dokumente;
- regjistrojë shënime për zgjidhjen;
- mbyllë ose risjellë një ankesë në trajtim.

Klienti mund të ndjekë statusin e ankesës, të lexojë përgjigjet dhe, pasi ankesa të zgjidhet, të japë një vlerësim nga 1 deri në 5.

## Rolinë e përdoruesve

### Klienti

Klienti mund të:

- regjistrohet dhe të hyjë në sistem;
- krijojë dhe menaxhojë ankesat e veta;
- bashkëngjitë dokumente;
- ndjekë ankesën përmes kodit unik;
- shohë historikun e statusit dhe komentet;
- marrë njoftime për ndryshimet;
- vlerësojë zgjidhjen e ankesës;
- ndryshojë profilin dhe fjalëkalimin.

### Administratori

Administratori mund të:

- shohë të gjitha ankesat;
- filtrojë dhe kërkojë ankesat sipas statusit, kategorisë dhe të dhënave të tjera;
- menaxhojë statusin, urgjencën dhe caktimin e stafit;
- përgjigjet klientëve dhe të shtojë komente;
- monitorojë ankesa me afat të kaluar;
- shohë statistika dhe grafikë;
- eksportojë të dhëna në CSV ose PDF;
- kontrollojë regjistrin e veprimeve administrative.

## Funksionalitetet kryesore

- **Autentikimi:** Hyrje me email dhe fjalëkalim, verifikim i email-it, rikuperim i fjalëkalimit dhe hyrje përmes Google, Facebook ose GitHub.
- **Menaxhimi i ankesave:** Krijimi, ndryshimi, fshirja, statusi, urgjenca, kategori dhe afati.
- **Ndjekja publike:** Qasje në statusin e ankesës përmes një kodi unik, pa nevojë për hyrje.
- **Historiku i statusit:** Ruajtja e çdo ndryshimi të statusit dhe e përdoruesit që e ka kryer atë.
- **Komunikimi:** Komente ndërmjet klientit dhe stafit, së bashku me njoftime në sistem.
- **Skedarët:** Bashkëngjitja dhe shkarkimi i dokumenteve të lidhura me një ankesë.
- **Vlerësimi:** Vlerësimi i zgjidhjes dhe komentimi i përvojës së klientit.
- **Raportimi:** Statistika sipas kategorisë, statusit dhe periudhave, si dhe eksportime CSV/PDF.
- **Siguria dhe gjurmueshmëria:** Kontrolli i roleve, ruajtja e fjalëkalimeve të hash-uara, kufizimi i llojeve të skedarëve dhe regjistri i veprimeve administrative.

## Strukturimi i informacionit

Sistemi ruan të dhëna për:

- përdoruesit dhe rolet e tyre;
- kategoritë e ankesave;
- ankesat dhe statusin aktual;
- historikun e ndryshimeve;
- komentet dhe dokumentet;
- vlerësimet;
- njoftimet;
- token-at për verifikim dhe rikuperim;
- regjistrin e veprimeve administrative.

Çdo ankesë lidhet me përdoruesin që e ka krijuar dhe mund të lidhet me një kategori, një administrator të caktuar dhe disa komente ose dokumente.

## Teknologjia e përdorur

- **Backend:** Python dhe Flask.
- **Bazë të dhënash:** MySQL / MariaDB.
- **Frontend:** HTML, CSS dhe JavaScript.
- **Autentikimi social:** Authlib për Google, Facebook dhe GitHub.
- **Siguria e fjalëkalimeve:** bcrypt.
- **Raportimi:** ReportLab për PDF dhe CSV për eksportime të tjera.

## Përfundim

Ky projekt shndërron procesin e menaxhimit të ankesave në një sistem të centralizuar, të gjurmueshëm dhe të lehtë për t'u përdorur. Ai u jep klientëve transparencë për statusin e kërkesave të tyre dhe stafit mjete për organizim, përgjigje, raportim dhe kontroll të procesit të trajtimit.
