# WGDashboard Monitor pour Home Assistant

[![Release](https://img.shields.io/github/v/release/Marlboro62/wgdashboard_monitor)](https://github.com/Marlboro62/wgdashboard_monitor/releases)
[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz/)
[![Marketplace Default](https://img.shields.io/badge/Marketplace-Default-41BDF5.svg)](https://www.home-assistant.io/integrations/marketplace/)
[![Licence](https://img.shields.io/github/license/Marlboro62/wgdashboard_monitor)](LICENSE)
[![Home Assistant 2024.11+](https://img.shields.io/badge/Home%20Assistant-2024.11%2B-41BDF5.svg)](https://www.home-assistant.io/)

[![CI](https://img.shields.io/github/actions/workflow/status/Marlboro62/wgdashboard_monitor/validate.yml?branch=main&label=CI)](https://github.com/Marlboro62/wgdashboard_monitor/actions/workflows/validate.yml)
[![Activité des commits](https://img.shields.io/github/commit-activity/y/Marlboro62/wgdashboard_monitor)](https://github.com/Marlboro62/wgdashboard_monitor/commits/main)

<p>
  ☕ <strong>Si cette carte vous est utile, vous pouvez soutenir le projet :</strong>
</p>

<div style="white-space: nowrap; line-height: 0;">
  <a
    href="https://www.buymeacoffee.com/Marlboro62"
    target="_blank"
    rel="noopener noreferrer"
    style="display: inline-block; text-decoration: none; vertical-align: middle;"
  ><img
    src="https://img.buymeacoffee.com/button-api/?text=Offrir%20un%20caf%C3%A9&emoji=%E2%98%95&slug=Marlboro62&button_colour=FF5F5F&font_colour=ffffff&font_family=Cookie&outline_colour=000000&coffee_colour=FFDD00"
    alt="Offrir un café sur Buy Me a Coffee"
    height="45"
    style="display: block; border: 0;"
  ></a>&nbsp;&nbsp;<a
    href="https://ko-fi.com/M4M2QL45X"
    target="_blank"
    rel="noopener noreferrer"
    style="display: inline-block; text-decoration: none; vertical-align: middle;"
  ><img
    src="https://storage.ko-fi.com/cdn/kofi6.png?v=6"
    alt="Soutenir le projet sur Ko-fi"
    height="45"
    style="display: block; border: 0;"
  ></a>
</div>

Intégration custom pour suivre l'état de vos peers WireGuard : qui est connecté, dernier handshake, volume de données échangées. Deux sources de données au choix :

- **WGDashboard** (API REST) — via [WGDashboard](https://github.com/donaldzou/WGDashboard) ;
- **Routeur OpenWrt** (WireGuard en SSH) — lecture directe sur le routeur, **sans WGDashboard** (depuis la `0.5.0`).

## Fonctionnalités

- **Deux sources** : WGDashboard (API REST) ou routeur OpenWrt (en SSH, via `wg show`) — mêmes capteurs dans les deux cas
- 1 `binary_sensor` par peer : connecté / déconnecté (basé sur la fraîcheur du dernier handshake)
- 1 `sensor` "dernier handshake" par peer (horodatage)
- 2 `sensor` de volume de données par peer (reçu / envoyé)
- 1 `sensor` global "peers connectés / total"
- Un peer ajouté dans WGDashboard reçoit ses entités sans redémarrage ; un peer supprimé devient indisponible
- Clé API refusée : Home Assistant demande la nouvelle clé (réauthentification), sans supprimer l'intégration
- Adresse publique et IP VPN des peers réservées aux **administrateurs** (depuis la `0.6.0`) : elles ne sont plus dans les attributs des capteurs, la [carte WireGuard](https://github.com/Marlboro62/serveur-ha-card) les demande à part
- Diagnostics téléchargeables, sans la clé API, l'adresse du serveur, les clés, IP et noms des peers
- Configuration 100% via l'UI (pas de YAML requis)
- Interface en **français**, **anglais**, **polonais**, **allemand**, **espagnol**, **italien** et **néerlandais** : noms des entités et écrans de configuration dans la langue de Home Assistant (Paramètres → Système → Général), par exemple « Téléphone connecté », « Téléphone données reçues ». Les autres langues affichent l'anglais. Les identifiants des entités déjà créées (`binary_sensor.…_connected`) ne changent pas : vos automatisations et cartes continuent de fonctionner. Une nouvelle installation crée ses identifiants dans la langue de Home Assistant

## Installation

### Avec le Marketplace (recommandé)

1. Dans le **Marketplace** de Home Assistant, cherchez **WGDashboard Monitor** et installez-la.
2. Redémarrez Home Assistant.

Si l'intégration n'apparaît pas encore dans la recherche du Marketplace, ajoutez le dépôt à la main : menu **⋮** → **Dépôts personnalisés**, adresse `https://github.com/Marlboro62/wgdashboard_monitor`, type **Intégration**, puis cherchez **WGDashboard Monitor**.

## Configuration

Dans Home Assistant : **Paramètres → Appareils et services → Ajouter une intégration** → *WGDashboard Monitor*, puis **choisir la source**.

### Source WGDashboard (API REST)

1. Sur votre WGDashboard : **Settings** → tout en bas → activer **API Key** → **Create**
2. Choisir **WGDashboard (API REST)** et renseigner :
   - **Host URL** : ex. `http://192.168.1.14:10086`
   - **API key** : la clé créée à l'étape 1
   - **Config name** : le nom de votre configuration WireGuard (généralement `wg0`)
   - **Vérifier le certificat SSL** : à décocher seulement pour une adresse `https://` avec un certificat auto-signé

### Source Routeur OpenWrt (WireGuard en SSH)

Pour un WireGuard qui tourne **directement sur un routeur OpenWrt**, sans WGDashboard. Choisir **Routeur OpenWrt (WireGuard en SSH)** et renseigner :

- **Host** : IP ou nom d'hôte du routeur, ex. `192.168.1.1`
- **Port SSH** : généralement `22`
- **Utilisateur** : généralement `root`
- **Mot de passe** *ou* **Clé privée SSH** (au moins l'un des deux)
- **Interface WireGuard** : généralement `wg0`

L'intégration lit `wg show <interface> dump` par SSH. Les **noms des peers** proviennent du champ `description` de chaque peer dans la config du routeur (ce que vous saisissez dans LuCI) ; à défaut, le début de la clé publique est utilisé. Assurez-vous que l'accès SSH est activé sur le routeur et que le paquet `wireguard-tools` (commande `wg`) est présent.

## Gérer un serveur WireGuard de secours

Ajoutez l'intégration une seconde fois avec l'IP de votre LXC de secours. Vous obtiendrez deux jeux d'entités distincts (un par appareil), que vous pouvez combiner dans une automatisation pour être alerté si le principal tombe.

## ⚠️ Note sur le format de l'API

La documentation publique de WGDashboard est encore incomplète et le format JSON exact peut légèrement varier selon la version (3.x / 4.x). Le parsing dans `coordinator.py` essaie plusieurs noms de champs connus. Si vos entités remontent des valeurs vides, ouvrez une [issue](https://github.com/Marlboro62/wgdashboard_monitor/issues) avec les **diagnostics** de l'intégration (Paramètres → Appareils et services → WGDashboard Monitor → ⋮ → Télécharger les diagnostics) : la clé API, l'adresse du serveur, les noms, les clés et les adresses IP des peers y sont masqués. En mode debug (`custom_components.wgdashboard_monitor: debug`), le journal indique seulement le nombre de peers et les noms des champs reçus, jamais leurs valeurs : l'intégration n'écrit aucune clé WireGuard dans le journal.

## Ping et traceroute par device

Cette intégration ne fait pas de ping/traceroute elle-même (WGDashboard n'expose pas ça par API). Combinez-la avec l'intégration native **Ping (ICMP)** de Home Assistant sur les IP de vos peers pour avoir la latence en direct.

## Licence

[AGPL-3.0](LICENSE) © 2026 Marlboro62
