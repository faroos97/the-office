# Second brain : quatre directions de widget

Maquettes seulement. Rien n'est branché et aucun widget n'est installé.

| Fichier | Idée | Formats montrés | Point fort | Limite |
| --- | --- | --- | --- | --- |
| `direction-A.html` | **L'arbre.** Une branche par catégorie, jaune et épaisse si elle attend une réponse. Les racines sont les raccourcis. | compact, barre latérale, étendu | Le nombre de questions se lit en premier. Le type de chaque élément existe déjà dans les lignes `ÉTAT`. | Un même projet est éparpillé sur plusieurs branches. |
| `direction-B.html` | **Les neurones.** Un neurone par sujet. Un clic allume tout ce qui est lié. | compact, étendu | Retrouve le contexte d'une question. | La plus longue à lire d'un coup d'œil. Les liens sont à produire. |
| `direction-C.html` | **Le métro.** Une ligne par sujet, pleine jusqu'à la station « Toi », pointillée ensuite. | compact, étendu | Montre ce qui est fait, ce qui attend une réponse et ce que la réponse débloque. | Serrée au-delà de 8 sujets. Chaque élément doit avoir un sujet. |
| `direction-D.html` | **Le cadran.** 14 jours autour de l'heure : l'attente à gauche, l'avenir à droite. | compact, étendu | Les échéances et les oublis se voient par leur position. | Les éléments du même jour s'entassent. |

**Recommandation : C**, parce qu'elle répond à « qu'est-ce que ma réponse débloque ? ». A est le choix le plus simple à alimenter.

Toutes gardent les questions ouvertes, les blocages, les rencontres, les échéances, les PR avec leur CI, les décisions avec date et source, les agents fermés (livré, reste ouvert) et les raccourcis (fichier, skill, règle). « Orchestrateur » ramène sa fenêtre devant.

## Données affichées

Ce dépôt est public. Les pages contiennent donc des données inventées. Si `donnees-locales.js` est présent à côté, elles affichent les vraies. Ce fichier est ignoré par git et ne doit jamais être publié.

## Sources de données prévues

| Contenu | Source | État |
| --- | --- | --- |
| Questions, blocages | Ligne `ÉTAT` de chaque session, lue par `tree.py` | Existe, mais le tableau oublie une session après 60 minutes de silence. Il faut une table SQLite durable. |
| PR et CI | `gh pr list --json number,title,isDraft,mergeable,statusCheckRollup` | Testé. À lire toutes les 5 minutes environ. |
| Agents fermés | `reaper.log` et `reaper_registry.json` | Donnent la fermeture seulement. « Livré » vient de la dernière ligne `FINI`, « reste » des questions encore ouvertes. |
| Décisions | Réponse enregistrée quand une question est réglée | À créer. |
| Échéances, rencontres | Aucune source fiable aujourd'hui | À créer : une commande pour l'Orchestrateur. |
| Raccourcis | Un fichier JSON tenu à la main | À créer. |
| Sujets et liens (B, C) | Un champ « sujet » donné par l'agent | À créer. |

**Une question ne se ferme jamais toute seule au message suivant.** Dans les conversations lues, ce message parlait souvent d'autre chose. Elle se ferme par « C'est réglé », par un fait vérifié (PR fusionnée ou fermée) ou par un signal explicite de l'agent. Les questions qui citent la même PR sont regroupées.

## Comment le widget s'ouvre sur Windows 11

| Option | Coût | Verdict |
| --- | --- | --- |
| **Fenêtre Python avec pywebview** | 0 $, un paquet à installer | **Recommandée.** Sans barre de titre, toujours devant, et elle réutilise ce HTML. WebView2 est déjà présent. |
| tkinter | 0 $, déjà présent | Possible, mais tout le dessin est à refaire. |
| Tauri | 0 $, outils C++ de Visual Studio à ajouter | Bon résultat, installation plus lourde. |
| Electron | 0 $ | Fonctionne, mais embarque un navigateur complet. |
| Edge `--app` | 0 $, rien à installer | Bon pour un essai. Garde une barre de titre et ne reste pas devant. |
| Panneau Widgets de Windows 11 | 0 $, application à empaqueter | Un tiers peut y publier, mais seulement des cartes adaptatives dans un panneau à ouvrir. Aucune de ces quatre vues n'y est possible. |

Démarrage : une tâche planifiée à l'ouverture de session, séparée de la tâche `TheOffice`.

**Pas encore testé :** pywebview sur ce poste (non installé), la mise au premier plan d'un terminal précis et la barre latérale qui réserve sa place à l'écran. Ces trois essais viennent avant toute construction.

## Effort estimé

Temps d'un agent, essais compris, à confirmer après les trois essais.

| Étape | Temps |
| --- | --- |
| Essais de fenêtre, premier plan, démarrage | 15 à 20 min |
| Table durable et collecte des questions, PR, décisions, agents fermés | 25 à 35 min |
| Vue choisie, branchée, en deux formats | 15 à 25 min |
| Vérifications et corrections | 15 à 20 min |

Total : environ 1 h 10 à 1 h 40. B et C demandent en plus le champ « sujet ».

Sources : [fournisseurs de widgets](https://learn.microsoft.com/windows/apps/develop/widgets/widget-providers), [widgets PWA](https://learn.microsoft.com/microsoft-edge/progressive-web-apps/how-to/widgets), [pywebview](https://pypi.org/project/pywebview/), [démarrage Tauri](https://v2.tauri.app/plugin/autostart).
