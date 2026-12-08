# Télécommande Hi-Fi pour un Raspberry Pi lecteur Deezer

Une petite appli web, à ouvrir depuis le téléphone, pour piloter un Raspberry Pi
qui joue Deezer (web) vers un DAC USB : lecture, recherche, bibliothèque, réglage
du son avec EasyEffects et spectre en direct.

Pas de Bluetooth : le son ne quitte jamais la chaîne Pi → USB → DAC. Le téléphone
ne fait que télécommande, en Wi-Fi.

## Ce qu'elle fait

- **En cours** : pochette en haute définition, titre, artiste, album, année,
  barre de lecture, précédent / lecture / suivant, coup de cœur, file « À suivre ».
  Elle indique aussi le format de la source et celui envoyé au DAC, par exemple :
  `Deezer FLAC 16 bits · 44,1 kHz → DAC 32 bits · 192 kHz (rééchantillonné)`.
- **Chercher** : titres, albums, artistes ; fiches album et artiste.
- **Ma musique** : Flow et ses humeurs, playlists et coups de cœur (à ouvrir, lire
  ou lire en aléatoire), artistes et albums suivis.
- **Son** : spectre en direct (48 bandes, 25 Hz – 20 kHz) et égaliseur 10 bandes
  d'EasyEffects : activer ou contourner, changer de préréglage, pré-ampli, bandes,
  remettre à plat, enregistrer un préréglage.
- Installable comme appli sur l'écran d'accueil (PWA).

## Comment ça marche

```
téléphone ──HTTP :8090──▶ server.py ──DevTools :9222──▶ Chromium (deezer.com)
                              │
                              ├── D-Bus MPRIS (secours si DevTools ne répond pas)
                              ├── GSettings + CLI ──▶ EasyEffects
                              └── pw-record (moniteur du DAC) ──▶ FFT ──▶ spectre (SSE)
```

- `server.py` : serveur HTTP (bibliothèque standard Python). Il injecte un petit
  script dans l'onglet Deezer via le protocole Chrome DevTools et s'appuie sur le
  lecteur de la page (`window.dzPlayer`) et sur l'API interne du site. L'API
  publique `api.deezer.com` sert à la recherche et aux pochettes en 1000 px.
- `sound.py` : pilotage d'EasyEffects (GSettings et ligne de commande), format
  réel du DAC lu dans `/proc/asound`, spectre calculé avec numpy à partir de
  `pw-record`.
- `static/` : l'interface, en HTML/JS sans dépendance.

> Le pilotage de la lecture repose sur le fonctionnement interne du lecteur web de
> Deezer, qui n'est ni documenté ni garanti : une mise à jour du site peut le casser.
> Projet personnel, sans lien avec Deezer.

## Installation sur le Pi

Testé sur un Raspberry Pi 5 sous Raspberry Pi OS (trixie), session labwc
(Wayland), PipeWire, un DAC USB et un compte Deezer connecté dans Chromium.

1. Paquets :

   ```sh
   sudo apt install python3-websocket python3-dbus python3-gi python3-numpy \
                    pipewire-bin easyeffects
   ```

2. Copier le dossier dans `~/deezer-remote`.

3. Lancer Chromium sur Deezer avec le port DevTools ouvert, dans
   `~/.config/labwc/autostart` (le port n'écoute que sur 127.0.0.1) :

   ```sh
   chromium --app=https://www.deezer.com/fr/ \
            --user-data-dir=$HOME/.config/chromium-deezer \
            --remote-debugging-port=9222 \
            --autoplay-policy=no-user-gesture-required &
   ```

   `restart-chromium.sh` relance ce Chromium à partir de cette ligne (utile
   après l'avoir modifiée, ou depuis une session SSH).

4. Démarrer EasyEffects en service avec la session, avec
   `~/.config/autostart/easyeffects-service.desktop` :

   ```ini
   [Desktop Entry]
   Type=Application
   Name=EasyEffects (service)
   Exec=easyeffects --gapplication-service
   ```

5. Installer le serveur comme service utilisateur :

   ```sh
   mkdir -p ~/.config/systemd/user
   cp ~/deezer-remote/deezer-remote.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now deezer-remote
   ```

6. Ouvrir `http://<ip-du-pi>:8090` sur le téléphone, puis « Ajouter à l'écran
   d'accueil ».

Variables d'environnement facultatives : `REMOTE_HOST` (défaut `0.0.0.0`),
`REMOTE_PORT` (défaut `8090`), `CDP_PORT` (défaut `9222`).

### Conseil : Wi-Fi sans économie d'énergie

L'économie d'énergie du Wi-Fi du Pi retarde les paquets et fait saccader le
spectre. Pour la couper sur la connexion utilisée :

```sh
sudo nmcli connection modify "<nom-de-la-connexion>" 802-11-wireless.powersave 2
```

## Sécurité

Le serveur n'a ni mot de passe ni HTTPS : il est fait pour le réseau local de la
maison. Ne l'exposez pas sur Internet (pas de redirection de port vers le 8090).
