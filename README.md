<p align="center">
  <img src="docs/images/logo.svg" alt="" width="96">
</p>
<h1 align="center">Home Pantry</h1>
<p align="center">A self-hosted food inventory for your house. Know what you have, what is about to expire and what to buy, without typing every item.</p>
<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-1c6b43" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/self--hosted-Docker%20Compose-1c6b43" alt="Self-hosted with Docker Compose">
  <img src="https://img.shields.io/badge/built%20on-Grocy-1c6b43" alt="Built on Grocy">
</p>

![Three phone screens: a scanned can with Add and Use buttons, a new product form, and a receipt review](docs/images/banner.png)

<p align="center"><sub>Screenshots use made-up food. The camera picture is a drawing.</sub></p>

It is built on [Grocy](https://grocy.info) and adds two small web pages:

- **iPhone scanner:** point the camera at a barcode. The picture freezes on the code it read, then you add it, use it, or create the product on the spot.
- **Cooked:** paste ChatGPT's ingredient list for a recipe, review it, and take it out of stock.
- **Receipt import:** paste ChatGPT's reading of a receipt or pantry description, review every row, then add it all. No API connection or API bill.

| Service | Port | What it does |
| --- | --- | --- |
| Grocy | 9283 | The inventory itself: stock, expiry dates, recipes, shopping list |
| Barcode Buddy | 9284 | Optional, for USB or Bluetooth scanners and the Android app |
| Receipt import and Cooked | 9285 | Pasted lists into and out of stock, after your review |
| iPhone scanner | 9286 (HTTPS) | Camera scanning |
| Certificate download | 9287 | Serves only the public certificate your phone needs |

## Read this first: security

This is for a **home network you trust**.

- **Never** forward these ports on your router or publish them through a tunnel or public proxy.
- The scanner and import pages have **no login**. Anyone on your network can open them and change your stock.
- The iPhone scanner needs you to trust a certificate authority that your server creates. Whoever has its private key (`config/caddy`) could impersonate websites to that phone. Keep that folder **and every backup of it** private. Remove the profile from the phone if you stop using this.
- Docker publishes ports on all network interfaces and bypasses some host firewalls (including ufw). If your server has a public IPv4 or IPv6 address, bind the ports to your LAN address in `compose.yaml`, for example `"192.168.0.10:9285:8000"`.
- The containers for the two web pages run with all Linux capabilities dropped, but as the root user.
- Change Grocy's default `admin` password immediately.
- `.env` holds your Grocy API key. Never commit or share it.
- Receipts can show names, addresses and partial card numbers. Cover them before sending a photo to ChatGPT or any other service.

What leaves your network:

| Data | Sent to | When |
| --- | --- | --- |
| A barcode number | [Open Food Facts](https://world.openfoodfacts.org) | The scanner sees a barcode Grocy does not know |
| A barcode number | Barcode Buddy's lookup services | You scan through Barcode Buddy |
| Whatever you paste or upload | ChatGPT | You choose to, by hand |
| Your product names, units and amounts | ChatGPT | You paste the Cooked prompt |

Grocy and Barcode Buddy are separate projects with their own behaviour; check their settings.

## You need

- A Linux server, NAS or computer with Docker and Docker Compose (about 1 GB of memory is enough)
- A fixed address for it on your network
- For scanning: an iPhone or another phone with a modern browser (tested mainly on iPhone-sized screens)

## 1. Start

```sh
git clone https://github.com/kyrheavy/home-pantry.git
cd home-pantry
cp .env.example .env
chmod 600 .env
```

Edit `.env` (for example `nano .env`):

| Setting | Value |
| --- | --- |
| `PUID`, `PGID` | The numbers printed by `id -u` and `id -g` |
| `TZ` | Your time zone, for example `Europe/London` |
| `PANTRY_HOST` | This server's home network address, for example `192.168.0.10` |

Leave `GROCY_API_KEY` empty for now.

```sh
docker compose up -d --build
docker compose ps
```

All five services should be running. After any later change to `.env`, run `docker compose up -d` again (`restart` does not reread it).

In the steps below, replace `SERVER` with your server's address.

## 2. Secure Grocy and create the key

1. Open `http://SERVER:9283` and sign in as `admin` / `admin`.
2. Change the password: user menu (top right) > **Change password**.
3. Wrench menu > **Manage API keys** > **Add**.
4. Put the key in `.env` after `GROCY_API_KEY=`, then run `docker compose up -d`.

## 3. Add units and locations

A new Grocy has the units `Piece` and `Pack` and the location `Fridge`. Under **Manage master data**, add:

| Menu | Name | Plural |
| --- | --- | --- |
| Locations | `Freezer` | |
| Locations | `Pantry` | |
| Quantity units | `Carton` | `Cartons` |
| Quantity units | `Can` | `Cans` |
| Quantity units | `Bag` | `Bags` |
| Quantity units | `g` | `g` |
| Quantity units | `ml` | `ml` |

These match [`prompt.md`](prompt.md). If you change them, change both.

## 4. Set up the iPhone scanner

1. In Safari, open `http://SERVER:9287/root.crt` and tap **Allow**.
2. Within a few minutes, open **Settings > Profile Downloaded** (or **General > VPN & Device Management**) and install it.
3. Open **Settings > General > About > Certificate Trust Settings** and turn on trust for the Caddy root.
4. Open `https://SERVER:9286`, allow the camera, then **Share > Add to Home Screen**.

The certificate travels over plain HTTP on your network. To check it was not swapped, compare its fingerprint on the server with the one the iPhone shows in the profile details:

```sh
sudo openssl x509 -in config/caddy/caddy/pki/authorities/local/root.crt -noout -fingerprint -sha256
```

### Scanning

1. Tap **Start camera** and point at one barcode. The picture freezes with a box on the code it read.
2. Check the name, set the quantity, then tap **Add**, **Use** or **Wrong item**.
3. For a new barcode, fill in the product (or choose one you already have) and tap **Create and add**.
4. Tap **Scan next**.

Good to know:

- Grocery barcodes do not contain expiry dates. Set **Usually lasts (days)** once, and the date is filled in as an estimate from then on. A blank date means "never expires".
- Names come from Open Food Facts, which is community-filled. Check them.
- A result that says **Check Grocy** means the outcome is unknown. Look before you scan again.
- Weighed (tare) products and parent products must be changed in Grocy.
- These scans do not appear in Barcode Buddy.

## 5. Import a receipt

1. Copy the box in [`prompt.md`](prompt.md) into ChatGPT with a receipt photo or a description.
2. Paste the whole reply into `http://SERVER:9285` and tap **Review items**.
3. Check each row: product, quantity, unit, location and date. **estimated** dates are guesses.
4. Tap **Check for problems** to test your edits, then **Add to Grocy**.

The unit must be the product's stock unit. When you link a receipt name to a product, it is remembered. Each list can be added only once.

## 6. After cooking

1. Open `http://SERVER:9285/cook` and tap **Copy prompt**. It contains your current stock.
2. Paste it into ChatGPT and describe or attach the recipe. You can also ask what to cook.
3. Paste the reply into the same page and tap **Review ingredients**.
4. Check each ticked row. Converted amounts are estimates.
5. Tap **Use from stock**.

Ingredients you do not stock, and rows with a unit that differs from the product's, start unticked. Using more than you have is refused. Each reply can be applied only once.

## 7. Barcode Buddy (optional)

Only needed for hardware scanners or its Android app. Open `http://SERVER:9284`, create a user, then set **Grocy API URL** to `http://grocy/api/` and give it a Grocy API key. If you do not want it, remove the `barcodebuddy` service from `compose.yaml`.

## Shopping list

Set a product's **Minimum stock amount** in Grocy. Then use **Stock actions > Add products that are below defined min. stock amount** on the shopping list page, or enable automatic adding in **Shopping list settings**.

## Back up and restore

Everything is in `config/`, `data/` and `.env`. **The backup contains your API key and certificate private key.**

```sh
docker compose stop
sudo tar -czf "$HOME/pantry-backup-$(date +%F).tar.gz" config data .env
sudo chmod 600 "$HOME/pantry-backup-$(date +%F).tar.gz"
```

Only after `tar` finishes without errors, run `docker compose start`. Copy the archive to another disk.

To restore, run these one at a time in this folder and stop if one fails:

```sh
docker compose stop
mv config config.old
mv data data.old
mv .env .env.old
sudo tar -xzpf "$HOME/pantry-backup-YYYY-MM-DD.tar.gz"
docker compose up -d
```

## Update

Back up first. The compose file follows the `latest` images, so a new release could change behaviour. This project was tested with Grocy 4.7.1.

```sh
git pull
docker compose pull --ignore-buildable
docker compose up -d --build
```

## Troubleshooting

| Problem | Fix |
| --- | --- |
| "Grocy rejected the API key" | Check `GROCY_API_KEY`, then `docker compose up -d` |
| No profile to install on the iPhone | iOS drops it after a few minutes: download again in Safari |
| Camera does not start | Use the `https://` address, finish the trust step, allow camera access |
| Certificate error after changing the address | Update `PANTRY_HOST`, then `docker compose up -d` |
| A page answers "421 Misdirected Request" | Use the IP address, a `.local` name, or add your name to `ALLOWED_HOSTS` |

## Develop

```sh
python3 -m venv .venv
.venv/bin/pip install -r importer/requirements-dev.txt
(cd importer && ../.venv/bin/pytest)
(cd scanner && ../.venv/bin/pytest && node --test tests/flow.test.mjs)
```

Issues and pull requests are welcome. Please report security problems privately through GitHub's **Security** tab rather than in a public issue.

## License

[MIT](LICENSE). Use it, change it, share it. Third-party code is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Grocy, Barcode Buddy, Caddy and Open Food Facts belong to their own projects and are not affiliated with this one.

Parts of this project were written with AI assistance. It comes with no warranty; review it before you rely on it.
