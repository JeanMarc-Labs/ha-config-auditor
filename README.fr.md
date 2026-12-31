# 🛡️ H.A.C.A — Home Assistant Config Auditor

<div align="center">

![Version](https://img.shields.io/badge/version-1.9.1-orange)
![HA](https://img.shields.io/badge/Home%20Assistant-2024.1+-blue)
![Tests](https://img.shields.io/badge/tests-70%20passed-brightgreen)
![License](https://img.shields.io/badge/license-MIT-green)
![HACS](https://img.shields.io/badge/HACS-Custom-blue)

**Auditez, détectez et corrigez automatiquement les problèmes de votre configuration Home Assistant.**

[Documentation complète](https://jeanmarc-labs.github.io/docs-haca/documentation.html) · [English README](README.md) · [Signaler un bug](https://github.com/JeanMarc-Labs/ha-config-auditor/issues)

</div>

---

## Pourquoi H.A.C.A ?

Au fil du temps, une installation Home Assistant accumule des automatisations obsolètes, des entités fantômes, des références cassées, des batteries qui se vident silencieusement et des problèmes de performance difficiles à repérer manuellement. H.A.C.A fait ce travail à votre place — automatiquement, en continu, depuis un panel dédié dans votre sidebar.

---

## Fonctionnalités

| Fonctionnalité | Description |
|---|---|
| 🔍 **Audit continu** | Scan automatique toutes les 60 min (configurable). Score de santé 0-100 exposé comme capteur HA. |
| ⚡ **Corrections 1-clic** | Prévisualisation avant/après. Application directe avec backup automatique YAML. |
| 🤖 **IA intégrée** | Explications, suggestions, optimisation d'automatisations et assistant conversationnel via votre LLM HA configuré. LLM API natif — pas de hacks de prompt. |
| 📊 **Historique & Tendances** | Suivi du score dans le temps. Diff entre scans. Rapports PDF, Markdown et JSON. Fréquence configurable (quotidien / hebdomadaire / mensuel). |
| 🔋 **Batteries + Prédictions** | Surveillance de tous les appareils. Prédiction de durée de vie par régression linéaire. Alertes 7 jours à l'avance. Export CSV. |
| 🗄️ **Recorder DB + Impact** | Détection et purge des entités orphelines. Analyse de l'impact par entité (écritures/jour, Mo/an). YAML exclude prêt à copier. |
| 🔒 **Sécurité** | Détection de secrets codés en dur, données sensibles exposées, configurations vulnérables. Opérations destructives réservées aux admins. |
| ✅ **Conformité** | Audit des conventions de nommage, icônes manquantes, zones manquantes, labels inutilisés — configurable par type. |
| 🗺️ **Complexité des zones** | Heatmap interactive de la complexité par zone. Suggestions de fusion et de découpage. |
| 🔄 **Redondances** | Détection des automations en double logique, candidates à la blueprintisation, et remplaçables par des fonctionnalités HA natives. |
| 🧩 **Helpers** | Onglet dédié à tous les `input_*` et timers avec détection des helpers jamais utilisés. |
| 🔗 **Serveur MCP (61 outils)** | Serveur Model Context Protocol intégré pour 12 agents IA : Claude Desktop, Cursor, VS Code, Windsurf, Cline, n8n et plus. |
| 🩺 **Radiographie** | La maison pièce par pièce, avec ses problèmes dessus. Pour chaque objet : ce qui l'utilise, et ce qui casse sans lui. |
| 🔁 **Remplacement d'appareil** | Un nouvel appareil prend la place d'un ancien : noms, automatisations, tableaux de bord et historique. Aperçu avant, annulation après. |
| 🗂️ **Graphe de dépendances** | Graphe animé de ce qui est relié à quoi. Fonctionne sans Internet, un clic ouvre la fiche de l'objet, exports CSV et Markdown. |

---

## Installation

### Via le Marketplace (recommandé, Home Assistant 2026.11 ou plus récent)

> Le Marketplace vous prévient quand une mise à jour est disponible.

1. **Paramètres → Marketplace** → **Ajouter grâce à un lien** (Home Assistant demande de connecter un compte GitHub la première fois)
2. Lien GitHub : `https://github.com/JeanMarc-Labs/ha-config-auditor` → **Ajouter**
3. Ouvrez **H.A.C.A** dans la liste → **Installer**
4. **Redémarrez Home Assistant** (redémarrage complet obligatoire)
5. **Paramètres → Appareils & Services → + Ajouter une intégration** → cherchez **H.A.C.A**

### Via HACS (avant Home Assistant 2026.11)

Le Marketplace a remplacé HACS dans Home Assistant 2026.11. Sur une version plus ancienne :

1. Dans HACS → **⋮** → **Dépôts personnalisés**
2. URL : `https://github.com/JeanMarc-Labs/ha-config-auditor` · Catégorie : **Intégration**
3. Recherchez **H.A.C.A** → **Télécharger**, puis les étapes 4 et 5 ci-dessus

> ✅ Le panel H.A.C.A apparaît dans la sidebar. Toute la configuration se fait depuis ce panel.

### Installation manuelle

```bash
git clone https://github.com/JeanMarc-Labs/ha-config-auditor.git
cp -r ha-config-auditor/custom_components/config_auditor /config/custom_components/
# Redémarrer HA, puis ajouter l'intégration depuis Paramètres → Appareils & Services
```

### Prérequis

- Home Assistant **2024.1** ou supérieur
- Python 3.12+ (inclus avec HA)
- Accès en lecture/écriture à `/config/`

---

## Navigation

Le panel H.A.C.A est organisé en **12 onglets principaux** :

| Onglet | Contenu |
|---|---|
| **Issues** | Toutes les issues détectées — 12 sous-onglets : Tous · Sécurité · Automations · Scripts · Scènes · Entités · Helpers · Performance · Blueprints · Dashboards · **Carte Zones** · **Redondances** |
| **Recorder** | Orphelins en base SQLite · **Impact** (écritures/jour, Mo/an) |
| **History** | Historique des scans, courbe de score, diff entre versions |
| **Backups** | Sauvegardes YAML créées avant chaque correction · **Appareils remplacés**, pour annuler un remplacement |
| **Reports** | Rapports PDF/Markdown/JSON |
| **Radiographie** | La maison étage par étage et pièce par pièce — voir [Radiographie](#radiographie) |
| **Graphe** | Graphe de dépendances, avec la fiche de chaque objet et l'export des relations |
| **Batteries** | Moniteur · **Prédictions** (régression linéaire) |
| **Chat** | Assistant IA conversationnel (LLM API natif, 61 outils MCP) |
| **Compliance** | Audit de qualité des métadonnées |
| **Intégrations** | Intégrations, cartes et thèmes, avec leur version, leurs mises à jour et ceux que rien n'utilise |
| **Config** | Ce que H.A.C.A ignore, options, seuils, token MCP, fréquence rapport, types d'issues activés |

---

## Score de santé

Le score, de 0 à 100, mesure ce qui fonctionne dans votre configuration. Chaque anomalie coûte des points selon sa gravité et sa catégorie, rapportés à la taille de votre installation. Plus une catégorie a déjà d'anomalies, moins chaque nouvelle coûte, jusqu'à un maximum par catégorie : en corriger une rapporte donc toujours quelque chose.

| Anomalie | Effet sur le score |
|---|---|
| Un problème de sécurité grave, comme un secret en clair | Le score passe sur 74 au lieu de 100 |
| Une entité disparue encore utilisée | Le score passe sur 84 au lieu de 100 |
| Les noms et descriptions manquants, tout l'onglet Conformité | Aucun : listés, mais gratuits |
| Une anomalie que vous [ignorez](#exclusions) | Aucun |

Pour le faire monter :

- **Par où commencer**, sous le score, nomme les cinq objets (une automatisation, une entité…) dont la correction rapporte le plus de points. Un clic n'affiche que leurs anomalies.
- **Issues → Toutes → Par objet** réunit les anomalies de chaque objet sur une ligne, les plus rentables d'abord.
- **Historique** nomme les anomalies apparues ou résolues entre deux scans, avec les points que chacune a pris ou rendus.

`sensor.haca_health_score` est *inconnu* après un démarrage, jusqu'au premier scan. Son attribut `score_model` indique le calcul utilisé (`4` depuis la 1.9.0) : ne comparez pas des scores issus de deux modèles différents.

---

## Radiographie

L'onglet **Radiographie** montre la maison étage par étage et pièce par pièce, une pastille par appareil, avec ses problèmes, ce qui y est indisponible et une pile faible. Les appareils sans pièce sont réunis en bas, à part des services (météo, comptes en ligne…), qui n'en ont pas besoin.

- **Filtres** — tous, ceux qui ont des problèmes, ceux qui ont une batterie (avec son niveau), ceux qui n'ont pas de pièce. La touche `/` mène à la recherche.
- **Maison / Liste** — la même maison dessinée, ou sous forme d'arbre utilisable au clavier seul.
- **Un clic ouvre la fiche** d'un appareil ou d'une pièce. Le bouton **Radiographie** d'une anomalie ouvre celle de son automatisation ou de son entité.

La fiche liste les anomalies de l'objet, avec leurs boutons habituels, et répond à trois questions :

| Rubrique | Ce qu'elle dit |
|---|---|
| **Utilisé par** / **Utilise** | Les automatisations, scripts, scènes, groupes, blueprints et tableaux de bord liés à l'objet, et ce dont il dépend lui-même. *Probable* signale un lien lu dans un template |
| **Ce qui casse sans cet objet** | Ce qui nomme l'objet, ou une de ses entités : la référence ne mènerait plus à rien |
| **Ce qui continue sans cet objet** | Ce qui l'atteint par une pièce, un étage, un label ou un groupe, et continue avec le reste |

Les liens sont ceux du dernier scan, lus dans Home Assistant seulement : H.A.C.A ne voit pas ce qu'utilisent Node-RED ou AppDaemon. Vérifiez-y aussi avant de supprimer quelque chose.

L'onglet **Graphe** dessine les mêmes objets sous forme de graphe animé, sans avoir besoin d'Internet, et un clic y ouvre la même fiche. Il ne dessine que les liens écrits par leur nom ; ceux qui passent par une pièce, un étage, un label, un template ou un tableau de bord sont dans la fiche. Les relations s'exportent en CSV ou en Markdown, pour tout le graphe depuis sa barre, pour un seul objet depuis sa fiche.

---

## Remplacer un appareil

Quand un appareil tombe en panne, ou laisse la place à un autre modèle, H.A.C.A donne sa place au nouveau : les automatisations, les tableaux de bord, les helpers et l'historique continuent.

Ajoutez d'abord le nouvel appareil à Home Assistant, et **ne supprimez pas l'ancien**. Puis, dans l'onglet **Radiographie**, ouvrez la fiche de l'ancien appareil et cliquez sur **Remplacer cet appareil** :

1. **Choisissez le nouvel appareil.** Seuls ceux qui font la même chose sont proposés, les plus récents et ceux que rien n'utilise en premier.
2. **Vérifiez les paires** : quelle nouvelle entité prend la place de quelle ancienne.
3. **Lisez l'aperçu** : chaque modification, fichier par fichier et tableau de bord par tableau de bord, et ce qui reste à faire à la main. Rien n'est encore écrit.
4. **Appliquez.**

Ce qui se passe :

- Chaque nouvelle entité prend l'`entity_id` de l'ancienne et continue son historique. L'ancienne reçoit un `entity_id` terminé par `_old`.
- Le nouvel appareil prend le nom, la pièce et les labels de l'ancien, sauf ce que vous lui avez déjà donné.
- Dans les automatisations, les blocs qui nomment l'appareil lui-même sont réécrits pour nommer l'entité quand il y en a une : le prochain remplacement n'y touchera pas.
- Les automatisations que ces entités déclenchent sont éteintes le temps de l'échange, puis rallumées.
- C'est tout ou rien : si Home Assistant devait refuser une seule modification, rien n'est écrit.

**Pour annuler** : onglet **Sauvegardes** → *Appareils remplacés*. Les dix derniers remplacements y sont. L'annulation est refusée si l'ancien appareil a été supprimé, ou si un fichier ou un tableau de bord modifié par le remplacement a changé depuis : gardez l'ancien appareil jusqu'à avoir vérifié que tout fonctionne.

La même chose existe sous forme d'[actions](#actions-ha), et l'outil MCP `haca_replace_device` donne aux agents IA l'aperçu seulement.

---

## Configuration

> ⚠️ **Toute la configuration se fait depuis le panel H.A.C.A** (onglet ⚙️ Config), pas depuis Paramètres → Appareils & Services.

| Option | Défaut | Description |
|---|---|---|
| `scan_interval` | 60 min | Intervalle de scan automatique (5–1440 min) |
| `battery_alert_threshold` | 20% | Seuil d'alerte batterie (pris en compte sans redémarrage) |
| `notifications_enabled` | true | Notifications HA lors de nouvelles issues HIGH |
| `report_frequency` | weekly | Fréquence du rapport automatique : `daily` / `weekly` / `monthly` / `never` |
| `ignore_off_automations` | false | Ignore les automatisations éteintes — sauf celle qu'une autre automatisation, un script ou une scène nomme, qui peut la rallumer |
| `mcp_server_enabled` | **désactivé** | Serveur MCP en HTTP — voir [Sécurité et vie privée](#sécurité-et-vie-privée) |
| `llm_api_enabled` | **désactivé** | Propose les outils H.A.C.A aux agents conversationnels HA |
| `llm_write_enabled` | false | Autorise ces agents à utiliser les outils d'écriture (administrateurs uniquement) |
| `proactive_agent_enabled` | **désactivé** | Analyse autonome et rapport IA périodique |

---

## Exclusions

Ce que vous excluez ne compte nulle part : ni dans le score, ni dans les capteurs, les Réparations, les notifications ou les outils MCP. **Configuration → Ce que HACA ignore** en donne la liste complète sur une page, et chaque ligne mène au réglage à modifier.

### Ignorer une seule anomalie

Le bouton **Ignorer** d'une anomalie n'écarte que celle-là : pour toujours, pour 7 ou 30 jours, ou jusqu'à une date, avec une raison si vous voulez vous en souvenir. L'effet est immédiat. L'anomalie reste ignorée si son automatisation est renommée, et revient au premier scan qui suit l'échéance.

Les anomalies ignorées sont repliées en bas de leur liste, chacune avec un bouton **Ne plus ignorer**.

### Ignorer des entités, des pièces et des étages

Trois moyens, cumulables, qui s'appliquent au prochain scan :

- **Le label `haca_ignore`** — ajoutez-le à toute entité, appareil ou pièce pour l'exclure de tous les scans. Sur une pièce, il couvre ses appareils et ses entités ; une entité placée dans une autre pièce que son appareil suit la sienne.
- **Les étages** — Home Assistant ne permet pas d'étiqueter un étage : cochez-le dans *Configuration → Ignorer un étage*. Toutes ses pièces sont couvertes, y compris celles ajoutées plus tard.
- **Des patterns glob** — *Configuration → Ignorer des entités avec un pattern*, un [glob](https://docs.python.org/3/library/fnmatch.html) par ligne (`sensor.bbq_*`, `climate.garage?`). Toute entité dont l'`entity_id` correspond est ignorée par tous les scans, exactement comme si elle portait le label.

Les automatisations, scripts et scènes rangés dans une pièce ou un étage exclus **restent audités** : une automatisation rangée dans *Garage* peut très bien piloter toute la maison. Pour en exclure une, posez le label sur elle.

Le label ne peut se poser que sur quelque chose que Home Assistant connaît. Une carte qui pointe vers une entité supprimée, ou un appareil éteint volontairement dont l'intégration ne démarre donc jamais, n'a aucune entrée dans le registre — il n'y a rien à étiqueter. Un pattern, lui, se compare à l'`entity_id` brut : il couvre aussi ces cas. Sur une anomalie *entité manquante*, *indisponible* ou *zombie*, le bouton **Ignorer** propose **Ignorer l'entité**, qui ajoute l'entity_id à la liste pour vous.

### Ignorer un seul contrôle sur une entité

Pour garder une entité dans l'audit tout en coupant un contrôle pour elle seule, donnez-lui un label dont l'ID est `haca_ignore_` suivi du type d'anomalie — le type qui figure dans l'ID de l'anomalie, en minuscules. Tous les autres contrôles continuent de s'appliquer.

Une alerte tempête ou fuite d'eau censée rester muette des mois : `HACA-AUTO-NEVER_TRIGGERED-8c1a6908` → label `haca_ignore_never_triggered`. Ajoutez aussi `haca_ignore_ghost_automation` pour le jour où, après s'être déclenchée une fois, elle restera muette 90 jours.

Home Assistant dérive l'ID d'un label du nom donné à sa création : un label nommé *HACA ignore never triggered* fonctionne donc aussi ; le renommer ensuite ne change pas son ID. Un label posé sur un appareil couvre toutes ses entités ; sur une pièce, tout ce qui y est rangé, automatisations, scripts et scènes compris. Les anomalies ainsi écartées ne comptent ni dans le score ni dans les Réparations. Pour couper un contrôle partout, utilisez plutôt *Configuration → Types d'issues à détecter*.

---

## Intelligence Artificielle

### LLM API natif HA

HACA s'enregistre comme **LLM API natif** dans Home Assistant. Configurez-le une seule fois :

> Paramètres → Assistants vocaux → [votre agent] → LLM API → **HACA**

Ensuite, Mistral, Gemini, Llama ou tout agent conversation HA peut utiliser les outils HACA nativement. Si l'agent préféré échoue (quota, timeout), l'agent suivant est essayé automatiquement.

**Lecture seule par défaut.** Rattacher l'API HACA à un agent, c'est la donner à tout ce qui parle à cet agent : un satellite Assist, une enceinte, une intégration Alexa ou Google. L'agent ne reçoit donc que les outils de lecture (diagnostiquer, expliquer, suggérer). Les outils qui écrivent — fichiers de configuration, appels de service comme `lock.unlock` — ne sont ajoutés que si **les deux** conditions sont réunies :

- **Configuration → Agents IA → Autoriser les outils d'écriture** est activé (désactivé par défaut), et
- la personne à qui appartient la conversation est administratrice de Home Assistant.

Un satellite vocal sans utilisateur authentifié n'est jamais administrateur. Quand les outils d'écriture sont retenus, l'agent ne les a tout simplement pas et le dit, au lieu d'échouer au milieu d'une opération.

### Chat IA

L'onglet **Chat** est un assistant IA conversationnel avec accès à **61 outils MCP** permettant de lire, créer, modifier et recharger toute configuration HA.

Exemples de requêtes :
```
"Crée un blueprint à partir de l'automatisation lumières_cuisine et applique-le aux 3 pièces similaires"
"Analyse les 5 automations avec le plus fort impact Recorder et génère un bloc d'exclusion YAML"
"Renomme toutes les entités de la zone Salon pour suivre la convention snake_case"
```

### Boutons IA sur les issues

Chaque issue dispose d'un bouton **IA** qui ouvre le Chat avec un prompt pré-rempli adapté au type d'issue :
- **66 types → Chat impératif** : l'IA exécute directement la correction via les outils MCP
- **8 types informationnels → Explication** : l'IA explique le problème avec des bonnes pratiques

Les issues à correction de champ simple (`no_description`, `no_alias`) affichent une modale avec suggestion éditable — pas besoin du Chat complet.

### Serveur MCP (61 outils)

Le serveur MCP intégré expose tous les outils H.A.C.A et HA aux agents IA externes :

```
# URL du serveur
http://homeassistant.local:8123/api/haca_mcp

# Header d'authentification
Authorization: Bearer <votre-token-haca>
```

**Catégories d'outils :** Audit HACA · Recherche & Découverte · Contrôle · Automations & Scripts · Blueprints · Scènes · Tableaux de bord · Monitoring · Helpers & Zones · Fichiers de configuration · Sécurité & Validation

**L'endpoint MCP exige un jeton d'administrateur.** Les outils écrivent des fichiers de configuration et peuvent appeler n'importe quel service, ce que Home Assistant réserve aux admins ; un jeton longue durée émis par un compte non-admin reçoit un `403`. Chaque appel de service passé par MCP est attribué au propriétaire du jeton dans le journal Home Assistant. `/api/haca_mcp/info` est également réservé aux admins.

Agents supportés : Claude Code · Claude Desktop · Cursor · VS Code/Copilot · Windsurf · Cline · Antigravity · Continue.dev · Open WebUI · n8n · HTTP/REST · Gemini CLI

---

## Sécurité et vie privée

H.A.C.A lit toute votre configuration, peut la réécrire, et peut en confier des morceaux à une IA. Cette section dit exactement ce que cela ouvre, ce qui quitte votre machine, et comment refermer chaque porte.

### Ce que H.A.C.A expose

| Surface | Qui peut l'atteindre | Installation neuve |
|---|---|---|
| Panneau H.A.C.A dans la barre latérale | Administrateurs uniquement | activé |
| 43 commandes WebSocket `haca/*` (tout ce qu'appelle le panneau) | Administrateurs uniquement | activé |
| 28 actions HA `config_auditor.*` | Administrateurs uniquement | activé |
| `/api/config_auditor/report/<fichier>` — rapports générés | Administrateurs authentifiés | activé |
| `/api/haca_mcp` — serveur MCP, 61 outils en HTTP | Jeton d'administrateur ; tout le reste reçoit `403` | **désactivé** |
| `/api/haca_mcp/info` — fiche de découverte MCP | Jeton d'administrateur | **désactivé** |
| API LLM H.A.C.A — les mêmes 61 outils proposés aux agents conversationnels HA | Outils de lecture : quiconque parle à cet agent. Outils d'écriture : administrateurs, et seulement si `llm_write_enabled` est activé | **désactivé** |
| Agent proactif — rapport périodique enrichi par l'IA | Tourne tout seul ; appelle le fournisseur d'IA configuré dans HA | **désactivé** |

Deux points méritent d'être connus sur ce tableau :

- **Les trois dernières lignes sont éteintes sur une installation neuve.** Ce sont les seules fonctions qui sortent du panneau : on ne les allume qu'en sachant ce qu'elles ouvrent, depuis Configuration → **Fonctions exposées**. Une entrée créée *avant* la v1.8.0 a été migrée avec les trois **activées**, pour que rien ne casse à la mise à jour ; si vous ne vous en êtes jamais servi, éteignez-les.
- **Les rapports ne sont pas des fichiers statiques.** Ils étaient autrefois servis par un chemin statique, que Home Assistant sert sans authentification, sous des noms prévisibles. Ils passent désormais par une vue authentifiée réservée aux administrateurs.

### Ce qui est envoyé à un LLM, et quand

H.A.C.A ne contacte jamais un fournisseur d'IA lui-même. Il appelle ce que vous avez configuré dans Home Assistant — une entité `ai_task`, ou un agent conversationnel — donc le fournisseur, le compte et la facturation sont ceux que vous y avez déjà réglés.

| Quand | Ce qui quitte votre instance |
|---|---|
| Vous appuyez sur le bouton **IA** d'une issue | Le type, la sévérité, le message et la recommandation de l'issue, plus l'ID d'entité ou l'alias |
| Vous écrivez dans l'onglet **Chat** | Votre message, plus ce que renvoient les outils que vous le laissez appeler |
| Vous ouvrez une modale de **suggestion de correction** | Le champ corrigé et l'automatisation qui l'entoure |
| Vous lancez l'**optimiseur d'automatisations** ou demandez une description | Le YAML de l'automatisation |
| **Agent proactif**, de lui-même | Score de santé, nombre d'issues par sévérité, et les 5 issues principales — ID d'entité plus les 100 premiers caractères de chaque message |

Seule la dernière ligne se produit sans que vous ayez rien demandé. Elle est éteinte sur une installation neuve, et `report_frequency: never` l'arrête sur une installation existante.

**La chaîne de repli mérite d'être comprise.** Un seul appel d'IA essaie *toutes* les entités `ai_task`, puis *tous* les agents conversationnels — votre pipeline Assist préféré d'abord, les autres dans l'ordre de découverte — jusqu'à ce que l'un réponde. Donc si votre agent local est éteint ou à court de quota, le même prompt part chez le fournisseur suivant que vous avez configuré, éventuellement un fournisseur cloud. Il n'existe pas de verrou de fournisseur par appel. Si cela compte pour vous : ne gardez qu'un seul fournisseur d'IA configuré dans Home Assistant, ou laissez l'agent proactif éteint.

### Comment tout désactiver

Tout ce qui précède est un interrupteur dans l'onglet **Configuration** du panneau :

| Option | Effet une fois désactivée |
|---|---|
| `mcp_server_enabled` | Les endpoints `/api/haca_mcp` ne sont pas enregistrés du tout |
| `llm_api_enabled` | L'API LLM HACA disparaît de Paramètres → Assistants vocaux |
| `llm_write_enabled` | Les agents conversationnels gardent les outils de lecture et perdent les 33 outils d'écriture |
| `proactive_agent_enabled` | Plus d'analyse autonome, plus de rapport IA |
| `report_frequency: never` | Garde la surveillance d'événements de l'agent, supprime le rapport périodique |

Modifier l'une des trois premières recharge l'intégration : le changement prend effet immédiatement. Supprimer l'intégration retire avec elle tous les endpoints et services ; `.haca_backups/` et `.haca_reports/` restent sur le disque, à vous de les effacer.

### N'exposez pas Home Assistant directement sur Internet

Chaque endpoint H.A.C.A exige un administrateur, mais un administrateur se prouve par un jeton porteur — et un jeton longue durée qui fuite donne à celui qui le détient vos fichiers de configuration, `lock.unlock` et `alarm_control_panel.disarm` par une seule adresse HTTP. C'est vrai de Home Assistant avec ou sans H.A.C.A ; H.A.C.A augmente ce qu'une seule URL permet d'atteindre.

Atteignez votre instance par Home Assistant Cloud, un VPN, ou un reverse proxy avec MFA devant. Ne redirigez pas le port 8123. Émettez les jetons MCP depuis un compte que vous pouvez révoquer, et révoquez-les dans Paramètres → Sécurité dès qu'un agent n'en a plus besoin.

---

## Types d'issues détectés

### 🤖 Automatisations & Scripts

| Type | Sévérité | Correction |
|---|---|---|
| `device_id_in_trigger` / `device_id_in_action` / `device_id_in_target` | 🔴 HIGH | ✅ Auto |
| `incorrect_mode_motion_single` | 🔴 HIGH | ✅ Auto |
| `template_simple_state` | 🟡 MEDIUM | ✅ Auto |
| `no_alias` / `no_description` | 🔵 LOW | ✅ Modale IA |
| `duplicate_automation` / `probable_duplicate_automation` | 🟡 MEDIUM | ✅ Chat IA |
| `potential_self_loop` | 🔴 HIGH | Manuel |
| `high_complexity_actions` | 🟡 MEDIUM | ✅ Chat IA |
| `deprecated_service` | 🔴 HIGH | Manuel |
| `script_blueprint_candidate` | 🟡 MEDIUM | ✅ Chat IA |

### 📦 Entités

| Type | Sévérité | Correction |
|---|---|---|
| `unavailable_entity` / `stale_entity` | 🔴/🟡 | Manuel |
| `zombie_entity` | 🟡 MEDIUM | ✅ Auto |
| `broken_device_reference` | 🔴 HIGH | ✅ Auto |
| `disabled_but_referenced` | 🟡 MEDIUM | Manuel |

### ⚡ Performance & Recorder

| Type | Sévérité |
|---|---|
| `expensive_template_states_all` | 🔴 HIGH |
| `high_parallel_max` | 🟡 MEDIUM |
| `recorder_high_impact` | 🟡 MEDIUM |

### 🛡️ Sécurité

| Type | Sévérité |
|---|---|
| `hardcoded_secret` | 🔴 HIGH |
| `sensitive_data_exposure` | 🔴 HIGH |

### ✅ Conformité

| Type | Sévérité |
|---|---|
| `compliance_no_friendly_name` / `compliance_raw_entity_name` | 🔵 LOW |
| `compliance_area_no_icon` / `compliance_unused_label` | 🔵 LOW |
| `compliance_automation_no_description` / `compliance_automation_no_unique_id` | 🔵 LOW |
| `compliance_entity_no_area` / `compliance_helper_no_icon` / `compliance_helper_no_area` | 🔵 LOW |

### 🗺️ Zones & Redondances *(v1.5.0)*

| Type | Sévérité |
|---|---|
| `area_high_complexity` | 🟡 MEDIUM |
| `area_split_suggested` | 🟡 MEDIUM |
| `area_merge_suggested` | 🔵 LOW |
| `redundancy_overlap` | 🟡 MEDIUM |
| `redundancy_blueprint_candidate` | 🟡 MEDIUM |
| `redundancy_native_ha` | 🔵 LOW |

---

## Actions HA

```yaml
# Audit complet
service: config_auditor.scan_all

# Scans sélectifs
service: config_auditor.scan_automations
service: config_auditor.scan_entities

# Prévisualiser une correction
service: config_auditor.preview_device_id
data:
  automation_id: "abc123"

# Appliquer une correction (avec backup automatique)
service: config_auditor.fix_device_id
data:
  automation_id: "abc123"
  dry_run: false  # true = simulation sans écriture

# Générer un rapport, en PDF, Markdown et JSON
service: config_auditor.generate_report

# Remplacer un appareil : simulé, sauf si dry_run vaut false
action: config_auditor.replace_device
data:
  old_device: "<id de l'appareil>"
  new_device: "<id de l'appareil>"
  dry_run: false
response_variable: remplacement

# L'annuler, avec le replacement_id renvoyé par l'action ci-dessus
action: config_auditor.undo_replace_device
data:
  replacement_id: "20261231_101500"
response_variable: annulation
```

---

## Intégration dans votre dashboard

```yaml
automation:
  - alias: "HACA : Alerte score santé bas"
    trigger:
      - platform: numeric_state
        entity_id: sensor.haca_health_score
        below: 70
    action:
      - service: notify.mobile_app
        data:
          title: "⚠️ Configuration HA dégradée"
          message: "Score : {{ states('sensor.haca_health_score') }}/100"
```

**Capteurs disponibles :**

| Capteur | Description |
|---|---|
| `sensor.haca_health_score` | Score de santé global (0–100) |
| `sensor.haca_total_issues` | Nombre total d'issues |
| `sensor.haca_automation_issues` | Issues d'automatisations |
| `sensor.haca_entity_issues` | Issues d'entités |
| `sensor.haca_battery_low_count` | Appareils sous le seuil batterie |
| `sensor.haca_battery_critical_count` | Appareils sous 10% |
| `sensor.haca_battery_threshold` | Seuil batterie actuel |

---

## Fichiers créés par H.A.C.A

```
/config/
├── custom_components/config_auditor/   # Code de l'intégration
├── .haca_backups/files/                # copie de chaque fichier avant que HACA le modifie
│   ├── automations.yaml/               #   un dossier par fichier, à son chemin
│   │   └── 20260314_143022.yaml
│   └── scripts.yaml/
│       └── 20260314_091500.yaml
└── .haca_reports/                      # Rapports générés
    ├── haca_report_20260314.pdf
    ├── haca_report_20260314.md
    └── haca_report_20260314.json
```

---

## Licence

MIT © JeanMarc-Labs

---

<div align="center">
<sub>H.A.C.A ne collecte aucune donnée. Tout traitement est local. L'IA utilise uniquement les LLM configurés dans votre Home Assistant.</sub>
</div>
