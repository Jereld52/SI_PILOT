# SI PILOT

**Cockpit de pilotage du système d'information, personnalisable pour chaque structure.**

Application métier autonome pour centraliser le parc informatique, les agents, les demandes,
les interventions, l'infrastructure, la cybersécurité, les contrats, le budget, les projets,
le RGPD, la documentation et les échéances. L'identité visuelle et le nom de la structure
se configurent depuis l'administration.

> **État actuel : socle et modules métier livrés.**
> Parc, agents, téléphonie, fournisseurs, licences, stock, tickets, interventions, contrats,
> budget, infrastructure, supervision, cybersécurité, projets, documentation, RGPD, réservations,
> communication, sauvegarde, exports, assistant IA et administration sont opérationnels. Les
> automatisations planifiées restent à venir.

---

## 1. Ce qui fonctionne aujourd'hui

- PostgreSQL 17 portable sous Windows, migrations Alembic et 92 tables métier.
- API FastAPI versionnée (`/api/v1`) documentée par OpenAPI.
- Authentification locale sécurisée : Argon2id, sessions serveur opaques, cookie `HttpOnly`,
  CSRF, verrouillage après échecs, révocation des sessions.
- **Double authentification TOTP** pour tous les comptes : QR code, application d'authentification,
  codes de secours à usage unique, réinitialisation par un administrateur, sans dépendance SMTP.
- Cookies `Secure` automatiques lorsque l'application est servie en HTTPS.
- Rôles et permissions : 6 rôles (dont DPO), 121 permissions, portées de données, surcharges utilisateur.
- Journal d'audit append-only avec chaînage de hash.
- Notifications in-app.
- Notifications e-mail avec serveur SMTP externe configurable (STARTTLS ou SSL), mot de passe
  chiffré, test d'envoi et boîte d'envoi interne avec statut.
- Tableau de bord connecté aux données réelles : 13 indicateurs, graphiques, alertes, activité.
- **Page Aujourd'hui** : pilotage complet de la journée avec réunions, déplacements,
  interventions, réservations, événements, actions et demandes dues ; charge horaire, créneaux
  libres, conflits de planning et suggestions. Les actions prioritaires de tous les modules
  restent accessibles avec liens directs et filtrage par permissions et modules actifs.
- **Mode pilotage** : vue plein écran avec horloge, prochaine activité, grille horaire, charge,
  déplacements et vigilances ; bandeau Maintenant / Ensuite sur toutes les pages, grande
  typographie, contraste renforcé, raccourcis clavier, export ICS et feuille de route imprimable.
- **Qualité des données** : détection des bons de commande sans engagement, contrats sans date de
  fin, équipements sans site ou affectation, doublons IP/MAC et imports en erreur ou non finalisés,
  avec liens de correction directs.
- Référentiels, agents, parc informatique, affectations et imports CSV/XLSX.
- **Nommage des équipements configurable** dans Administration → Paramètres : préfixe,
  catégorie, compteur continu et longueur du compteur, avec aperçu en direct.
  Modèles simples : `SI-0001`, `SI-PC-0001`, `PC-0001` ou modèle personnalisé, sans année.
- **Numérotation des documents configurable** dans Administration → Paramètres : format court
  avec année (`DEM-26-0001`), année complète (`DEM-2026-0001`) ou compteur seul (`DEM-0001`),
  longueur du compteur et aperçu en direct.
- **Arrivées & départs** : dossiers d'intégration et de sortie, checklists obligatoires ou
  facultatives, progression, échéances, détection des arrivées/départs sans dossier, dossiers en
  retard, points d'attention et alertes tableau de bord. L'assistant IA peut résumer les dossiers
  et les oublis.
- Parc enrichi par l'export WAPT : système, IP, dernier utilisateur, dernière connexion, groupes
  et données source complètes ; fiche détaillée et QR code par équipement.
- Téléphonie mobile : inventaire des 82 lignes, titulaires, forfaits et terminaux ; PIN/PUK
  chiffrés avec accès contrôlé et audité. Création, modification et suppression des lignes.
- Fournisseurs, licences, sièges et coûts annuels.
- **Achats** : devis et bons de commande rattachés aux fournisseurs, avec références DEV/BC,
  montants HT/TTC, TVA, statuts, **numéro d'engagement obligatoire et unique pour les bons de
  commande**, conversion d'un devis avec confirmation et saisie de l'engagement, et suivi des
  livraisons.
- **Stock IT** dédié : claviers, souris, écrans, casques, stations d'accueil, câbles et
  consommables, avec quantités, seuils d'alerte, valeur, mouvements et historique.
- **Réservations de matériel** : vidéoprojecteurs, sonorisation, écrans de projection, mallette
  de micros et enregistreurs, avec planning hebdomadaire, vérification en direct des conflits
  de créneau et ajout libre de matériel réservable. Réservations récurrentes, indisponibilités,
  export ICS, QR code par matériel et sortie/retour.- Contrats et prestataires : montants, préavis, reconduction, échéances et alertes.
- Budget informatique : exercices, lignes par catégorie, engagements, factures et disponible réel.
- Infrastructure : serveurs, VM, réseau, dépendances et supervision autorisée sans scan implicite.
  Un équipement peut être retiré de l'inventaire actif ou **supprimé définitivement** après confirmation.
- **Connexion WAPT** dans Administration : URL, identifiants, chemins API, test et synchronisation
  de l'inventaire ; clé privée et certificat importés comme fichiers (plus de chemin à saisir),
  vérification de la paire et signature des actions à distance (`/api/v3/trigger_host_action`).
- **Logiciels** dans Support & parc : parc logiciel remonté par WAPT, versions installées,
  mises à jour disponibles par logiciel et par poste, alertes sur le tableau de bord, catalogue
  et installation/désinstallation par équipement. Le déploiement direct nécessite une action
  signée WAPT et reste réalisé depuis la console WAPT lorsque la clé privée n'est pas disponible.
- **Sauvegarde et restauration** depuis Administration : export de la configuration JSON, dump
  PostgreSQL, archive ZIP complète (base, configuration, fichiers), import de configuration et
  restauration de base avec sauvegarde de sécurité automatique.
- **Sauvegardes Veeam** : connexion en lecture seule à l'API REST de Veeam Backup & Replication 12
  (jobs, sessions, dépôts, alertes), page Infrastructure → Sauvegardes, cache court et outil IA
  `veeam_backup_status`. Voir [`docs/VEEAM.md`](docs/VEEAM.md).
- **Veille automatique** : planificateur intégré pour les contrôles de supervision, la
  vérification Veeam, la sauvegarde complète de SI PILOT et un digest quotidien par e-mail, avec
  journal des exécutions et lancement manuel. Voir [`docs/SCHEDULER.md`](docs/SCHEDULER.md).
- **Rapport mensuel d'exploitation** : PDF du mois précédent (parc, support, sécurité,
  supervision, sauvegardes, contrats, projets, budget), téléchargeable depuis Statistiques ou
  envoyé automatiquement par e-mail.
- **Déploiement serveur** : export en kit, installation Windows avec service de démarrage
  automatique, ou pile Docker avec PostgreSQL, Nginx et volumes persistants. Voir
  [`docs/SERVER_DEPLOYMENT.md`](docs/SERVER_DEPLOYMENT.md).
- **Modules activables** : chaque module du menu peut être désactivé depuis Administration → Modules.
  Un module désactivé disparaît du menu, son URL directe affiche un écran dédié et le tableau de
  bord masque sa tuile. Tous les modules sont actifs par défaut et les données sont conservées.
- **Communication** : communications ciblées aux utilisateurs (tous, service, rôle ou sélection),
  publication avec notification interne et e-mail optionnel, suivi de lecture et archivage ;
  réunions d'équipe, de service, de projet, interparcs ou avec des partenaires externes (OFB,
  autres parcs, DREAL…), avec structures et participants externes, ordre du jour, compte rendu
  et décisions ; génération d'un **rapport de réunion PDF** prêt à diffuser ; formations avec
  organisme, dates, coût, caractère obligatoire et participants ; points de suivi 1:1 avec
  priorité, échéance et prochaine revue.
- **Gestion Active Directory** : création et modification d'utilisateurs, activation/désactivation,
  réinitialisation de mot de passe via LDAPS et gestion de l'appartenance aux groupes, avec audit.
- **Partages réseau** : suivi de l'espace libre des lecteurs et chemins UNC, seuils d'alerte et
  critique, contrôle manuel des volumes et remontée des alertes sur le tableau de bord.
- **Gestion des fichiers réseau** : analyse des partages et lecteurs (chemins et compte AD
  configurables, exclusions) avec volumétrie et évolution, doublons SHA-256, fichiers inactifs,
  auteurs des documents Office, arborescence visuelle des dossiers (taille et part en %),
  filtres appliqués aux indicateurs et tableaux (lecteur, dossier, extension, créateur, inactifs,
  recherche), explorateur filtrable, historique des analyses et export Excel/PDF de la vue filtrée.
  L'analyse s'exécute en tâche de fond côté serveur (progression en continu, délai sans progression,
  périmètre global ou limité à un lecteur/dossier), la première analyse est complète puis les
  suivantes comparent et réutilisent créateurs/empreintes des fichiers inchangés (nouveaux,
  modifiés, supprimés), la dernière analyse réussie reste consultable pendant une nouvelle analyse
  ou après un échec, et les erreurs comme l'historique restent affichées. Lecture rapide : auteurs
  Office (option désactivée par défaut), empreinte SHA-256 complète jusqu'à 256 Ko puis échantillon
  début/fin calculé en parallèle pour les gros fichiers. Les dernières analyses de chaque lecteur
  sont conservées : les cases à cocher « Lecteurs analysés » en haut de la page permettent d'afficher un ou plusieurs lecteurs (indicateurs, arborescence, explorateur et exports filtrés sur la sélection).
- Supervision globale : plans multiples de site, bâtiment, étage ou baie avec image de fond
  téléversée, équipements représentés et positionnés par glisser-déposer, dépendances, filtres,
  criticité et état des contrôles.
- Cybersécurité : incidents, actions, vulnérabilités, sauvegardes, certificats et audits.
- Projets : jalons, tâches, risques, décisions et avancement calculé.
- Documentation : métadonnées, tags, versions et téléversement/téléchargement de fichiers.
- Calendrier et actions : vue mensuelle, événements, échéances et actions à réaliser. Les
  réunions de Communication et les réservations de matériel apparaissent dans le calendrier.
- **Découverte réseau** : scan en lecture seule d'un sous-réseau privé, rapprochement avec le
  parc et l'infrastructure, ajout manuel des nouveaux hôtes dans un formulaire modifiable avec
  classement au choix : infrastructure, parc informatique ou fiches liées. L'assistant IA expose
  l'outil `network_discovery`.
- Administration → **Import / Export** : imports CSV/XLSX pour agents, parc, mobiles, fournisseurs,
  licences et infrastructure, avec prévisualisation, rapport et historique ; exports XLSX/PDF du
  parc, des lignes mobiles, de l'infrastructure, des tickets et des statistiques.
- Administration → **Sources de données** : connexion Active Directory en LDAP/LDAPS (configuration
  chiffrée, test, prévisualisation, synchronisation des agents, création et modification des
  utilisateurs, groupes) et enrichissement depuis Remote Desktop Manager par export CSV, sans
  jamais importer les secrets.
- Demandes IT : création simplifiée, actions rapides, priorités, SLA, assignation, commentaires,
  temps passé, historique complet et interventions liées. Un **copilote IA** résume la demande,
  propose une catégorie et une priorité, détecte les doublons et rédige une réponse.
- **Actions IA assistées** : création d'une action de suivi, d'une demande IT, d'une réunion ou
  d'un brouillon de communication, avec aperçu et confirmation.
- **Import intelligent de documents** : analyse IA de contrats, devis, bons de commande, factures
  et licences, extraction des dates et montants, création du contrat, du devis, du bon de commande,
  de la licence ou de la facture budgétaire, et archivage du fichier source dans la documentation.
  **Import en lot** : sélection multiple, analyse avec statut par fichier, vérification individuelle
  et archivage rapide de tout le lot. **OCR local Tesseract** pour les PDF scannés et les images,
  configurable dans les paramètres, **détection de doublons** (fichier, référence, fournisseur +
  montant) et **historique des imports** avec statut, destination et erreurs.
- Exports statistiques des tickets en XLSX/PDF par jour, semaine, mois ou année, avec synthèse,
  répartitions et détail.
- Page **Statistiques** consolidée : tickets, interventions, parc, contrats, budget, achats,
  sécurité, projets, téléphonie et documentation, avec export XLSX/PDF. L'onglet **Achats**
  filtre les devis et bons de commande par type, statut, fournisseur, engagement et recherche,
  avec des **indicateurs, statuts, montants et exports séparés** pour les devis et pour les bons
  de commande.
- RGPD : registre des traitements, collectes, demandes DPO, droits des personnes et violations.
- Exports RGPD : registre complet en XLSX/PDF, dossier d'une demande de droits et données
  personnelles détenues sur un agent, avec audit. Les PIN/PUK restent exclus.
- Exports détaillés XLSX et PDF du parc, des lignes mobiles et de l'infrastructure : toutes les
  colonnes des fiches, WAPT dynamique, historique des affectations, dépendances et supervision.
  Les PDF portent le logo de la structure, un titre, un en-tête et une pagination.
  Les PIN/PUK restent exclus des exports.
- Page **Exports sur mesure** : choix du jeu de données, des colonnes, des filtres (statut, type,
  site, période) et du format XLSX/PDF, pour produire un fichier ciblé.
- Administration : utilisateurs, rôles et permissions, journal d'audit, paramètres.
- **Identité personnalisable** : nom de l'application, nom de la structure, accroche, description,
  adresse de contact, logo et couleur principale, appliqués à l'interface, aux e-mails et aux PDF.
- **Assistant de première installation** : création du premier administrateur et de l'identité
  depuis le navigateur, sans ligne de commande.
- **Centre d'aide intégré** : guides par module, recherche, procédures d'exploitation, sauvegarde,
  mise à jour et dépannage.
- **Page Système** : diagnostic, versions, migrations, stockage, sauvegardes, contrôles de
  sécurité et rapport JSON téléchargeable.
- Recherche globale filtrée par permissions, couvrant agents, parc, téléphonie, infrastructure,
  stock, tickets et interventions, fournisseurs et licences, contrats, budgets, projets,
  cybersécurité, RGPD, réservations, calendrier et documentation.
- Interface React/TypeScript responsive, thèmes **Sombre**, **Clair** et **Moderne**, couleur
  principale personnalisable et navigation rétractable.
- Menu latéral regroupé en sections repliables (Pilotage, Support & parc, Infrastructure, Gestion,
  Conformité) pour réduire la hauteur et le nombre d'entrées visibles.
- Tableau de bord, statistiques et exports organisés en onglets pour limiter le défilement.
- Tuiles du tableau de bord personnalisables par utilisateur (sélection et ordre).
- Semaine en cours intégrée au tableau de bord dans l'onglet **Semaine**, avec accès au
  calendrier complet.
- Calendrier avec vues **jour, semaine, mois et année**, et affichage des réservations de
  matériel avec le nom du demandeur.
- Raccourci **Calendrier** placé directement sous **Vue générale** dans le menu, avec création
  d'un événement ou d'une réservation de matériel depuis le calendrier.
- Tri des colonnes au clic sur tous les tableaux de données, avec indicateur de sens.
- Cockpit d'accueil : état des 11 modules, chiffres clés, échéances, alertes, activité et graphiques.
- Tests backend : 68 tests passants (`pytest`), `ruff` et `mypy` sans erreur.
- Frontend découpé en pages chargées à la demande pour réduire le chargement initial.
- Déploiement Docker prévu (dev et production) et scripts Windows natifs.

## 2. Démarrage rapide (Windows, installation déjà réalisée)

```powershell
# Démarrer PostgreSQL portable
powershell -ExecutionPolicy Bypass -File .\scripts\windows\start-postgres.ps1

# Mode développement : API + frontend Vite
powershell -ExecutionPolicy Bypass -File .\scripts\windows\start-dev.ps1

# Mode application locale : frontend compilé servi par FastAPI
powershell -ExecutionPolicy Bypass -File .\scripts\windows\start-app.ps1 -OpenBrowser
```

- Développement : <http://127.0.0.1:5173>
- Application locale : <http://127.0.0.1:8081>
- Documentation API : <http://127.0.0.1:8081/api/docs>
- Santé : <http://127.0.0.1:8081/api/v1/health/ready>

### Raccourci bureau

Un raccourci **SI PILOT** est présent sur le bureau. Il exécute
`scripts\windows\launch.ps1`, démarre PostgreSQL si nécessaire, lance l'application et ouvre
le navigateur. Si l'application est déjà active, il ouvre simplement la page.

### Première installation

Au premier démarrage, si aucun administrateur n'existe, l'application ouvre automatiquement
l'**assistant de première installation** sur `/setup`. Il permet de renseigner :

- le nom de la structure et le nom de l'application ;
- l'accroche et la description ;
- le logo et la couleur principale ;
- le compte administrateur initial.

À la fin, l'assistant connecte directement l'administrateur et applique l'identité à toute
l'application. Aucun mot de passe par défaut n'est créé.

Les autres comptes se créent ensuite dans **Administration → Utilisateurs**. En secours, la
création d'un administrateur reste possible en ligne de commande :

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.cli create-admin `
  --email admin@example.org --first-name Admin --last-name "SI PILOT" --generate
```

### Centre d'aide

Le menu **Aide** et l'icône d'aide de la barre supérieure ouvrent un centre de documentation
intégré : prise en main, parc, support, infrastructure, gestion, conformité, administration,
exploitation et dépannage. Les articles sont recherchables et imprimables.

La page **Administration → Système** complète l'aide avec un diagnostic réel de l'application :
base de données, migrations, stockage, SMTP, WAPT, LDAP, sauvegardes, sécurité et volumétrie.

### Identité et personnalisation

L'identité de l'application se règle dans **Administration → Paramètres → Identité de
l'application** lorsque l'on dispose de la permission `admin.settings.manage` :

- nom de l'application et nom de la structure ;
- accroche et description affichées sur l'écran de connexion ;
- adresse de contact ;
- logo (PNG, JPEG ou WEBP, 4 Mo maximum) ;
- couleur principale utilisée par l'interface et les exports PDF.

Les valeurs sont stockées en base, appliquées sans redémarrage et chaque modification est
auditée. Le logo est conservé localement dans le répertoire de stockage de l'application.
Les exports PDF, les e-mails et les notifications reprennent automatiquement l'identité
configurée.

## 3. Installation complète

- **Windows natif** : voir [`docs/INSTALL_WINDOWS.md`](docs/INSTALL_WINDOWS.md).
- **Docker** : voir [`docs/DOCKER.md`](docs/DOCKER.md).
- **Sauvegarde / restauration** : voir [`docs/BACKUP_RESTORE.md`](docs/BACKUP_RESTORE.md).
- **Assistant IA et fournisseurs** : voir [`docs/ASSISTANT_IA.md`](docs/ASSISTANT_IA.md).
- **OCR des documents** : voir [`docs/OCR.md`](docs/OCR.md).
- **Contrôle qualité des données** : voir [`docs/DATA_QUALITY.md`](docs/DATA_QUALITY.md).
- **Arrivées et départs** : voir [`docs/ONBOARDING.md`](docs/ONBOARDING.md).
- **Réunions interparcs et rapports** : voir [`docs/MEETING_REPORTS.md`](docs/MEETING_REPORTS.md).
- **Veille et planification** : voir [`docs/SCHEDULER.md`](docs/SCHEDULER.md).
- **Déploiement serveur 24/7** : voir [`docs/SERVER_DEPLOYMENT.md`](docs/SERVER_DEPLOYMENT.md).
- **Sécurité** : voir [`docs/SECURITY.md`](docs/SECURITY.md).
- **Centre d'aide** : voir [`docs/HELP.md`](docs/HELP.md).
- **Architecture** : voir [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

Script d'installation reproductible :

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\setup-windows.ps1
```

Il installe Node.js si nécessaire, télécharge PostgreSQL portable, initialise le cluster,
génère `backend/.env` avec un secret aléatoire, applique les migrations, charge les référentiels
et compile le frontend. Il ne crée pas de compte administrateur automatiquement.

## 4. Stack

| Couche | Technologies |
|---|---|
| Backend | Python 3.13, FastAPI, SQLAlchemy 2.0, Pydantic 2, Alembic |
| Base | PostgreSQL 17 (SQLite réservé aux tests) |
| Frontend | React 19, TypeScript, Vite 6, Tailwind CSS 4, TanStack Query |
| UI | Composants inspirés de shadcn/ui, Radix, lucide-react, Recharts, sonner |
| Sécurité | Argon2id, sessions serveur, CSRF, RBAC, audit chaîné |
| Déploiement | Windows natif, Docker Compose, Nginx |

## 5. Charte graphique

Logos officiels : `assets/logoweb.png` pour l'écran de connexion, `assets/favicon.png` et
`assets/pnf-logo.jpg` pour l'emblème. Couleurs : bordeaux `#772B2F`, sauge `#cdc97e`, vert
forêt `#4a8a33`, jaune `#f6db43`, sur un fond sombre crème. Détail :
[`docs/BRANDING.md`](docs/BRANDING.md).

## 6. Structure

```text
backend/     API, modèles, services, migrations, tests
frontend/    application React/TypeScript
infra/       Dockerfiles, Compose, configuration Nginx
scripts/     scripts Windows (démarrage, sauvegarde, restauration)
modeles/     fichiers d'import fournis localement, non versionnés
assets/      logos et icônes
docs/        architecture, installation, sécurité, exploitation
.runtime/    PostgreSQL portable, logs, sauvegardes locales (ignoré par Git)
```

## 7. Commandes utiles

```powershell
# Backend
cd backend
.\.venv\Scripts\pytest.exe -q
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\mypy.exe app
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m app.cli seed

# Frontend
cd frontend
npm run dev
npm run build
```

## 8. Règles du projet

- Aucune donnée fictive en production ; seuls les référentiels sont préchargés.
- Aucun bouton décoratif : toute action affichée est opérationnelle.
- Aucune suppression physique des données sensibles ; archivage ou anonymisation.
- Aucun mot de passe en clair, aucun secret dans le dépôt.
- Aucun scan réseau ou action administrative sans autorisation explicite.
- L'assistant IA est facultatif et configurable : OpenAI, Azure OpenAI, Mistral, Groq,
  OpenRouter, Gemini, Anthropic, Albert API, Ollama, Open WebUI ou tout endpoint compatible
  OpenAI. La clé est chiffrée, le contexte du parc est optionnel et les modèles disponibles
  peuvent être chargés depuis le fournisseur.
- **Centre d'aide IA** : menu dédié regroupant les aides par domaine (support, parc, achats,
  contrats, budget, infrastructure, sécurité, agents, documents, RGPD, pilotage), l'import
  intelligent, les outils disponibles et l'historique des demandes IA.
- **Espace de travail IA plein écran** : menu latéral, conversation, raccourcis, catalogue des
  outils par domaine, actions assistées, intégrations (WAPT, Veeam, OCR, découverte réseau,
  supervision, partages, calendrier, SMTP, LDAP) et historique. Le catalogue évolue avec les
  permissions et les modules actifs.
- **Conversations IA persistantes** : sauvegarde automatique, reprise depuis l'historique,
  renommage, recherche, archivage, suppression et export Markdown ou PDF. Chaque utilisateur ne
  voit que ses propres conversations.
- **IA conformité et documentation** : analyse du registre RGPD, aide à l'analyse d'impact et aux
  durées de conservation, recherche documentaire avec sources, génération de procédures depuis les
  tickets résolus, contrôle de cohérence documentaire et création de brouillons de documents.
- **Boutons Assistant IA contextuels** dans les pages métier, avec une bulle expliquant ce que
  l'assistant peut faire sur l'écran courant.
- **Suggestion IA dans les formulaires** : demande IT, communication, réunion, intervention,
  projet et contrat. Le texte est généré à partir du titre et du contexte, avec aperçu modifiable,
  choix du ton et de la longueur.
- **Assistant IA contextuel** : bouton « Analyser avec l'IA » sur une fiche équipement, une demande
  IT ou un poste de la page Logiciels. Contexte ciblé (état, garantie, affectation, mises à jour
  WAPT, description, commentaires, équipements liés), actions rapides, suggestions de suivi,
  réponses mises en forme et copie.
- **Outils IA de lecture** : l'assistant interroge réellement le parc, les équipements en panne ou
  à renouveler, les garanties, les demandes ouvertes ou en retard, les mises à jour WAPT, les
  logiciels d'un poste, les contrats, les partages réseau, les incidents, les certificats,
  l'infrastructure, les utilisateurs, Veeam, la découverte réseau, le briefing du jour et le bilan
  mensuel. Les outils respectent les permissions et les portées de données.
- **Actions assistées** : l'assistant peut proposer une action de suivi ; elle n'est créée qu'après
  confirmation dans l'interface et si l'utilisateur possède la permission requise.
- Toute mutation est auditée.

## 9. Feuille de route

| Phase | Contenu | État |
|---|---|---|
| Phase 1 | Audit et conception | Terminée |
| Phase 2 | Socle technique, auth, rôles, dashboard, administration | **Terminée** |
| Phase 3 | Référentiels, agents, parc enrichi WAPT, téléphonie, imports, QR codes, exports, fournisseurs, licences, stock, demandes IT, interventions, contrats, budget | **Livrée** |
| Phase 4 | Infrastructure, cybersécurité, projets, RGPD, documentation | **Livrée** |
| Phase 5 | Assistant IA multi-fournisseurs (OpenAI, Mistral, Gemini, Anthropic, Ollama, Open WebUI) | **Livrée** |
| Phase 6 | Automatisations, notifications, exports, sauvegardes, industrialisation | Planifiée |

Détail : [`docs/ROADMAP.md`](docs/ROADMAP.md).

## 10. Licence et propriété

Logiciel de pilotage du système d'information, personnalisable pour chaque structure.
Les composants open source conservent leurs licences respectives.
