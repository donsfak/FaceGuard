# Workflow GitHub de FaceGuard

Toute modification de `main` passe par une pull request (PR). Les [règles de protection](https://github.com/donsfak/FaceGuard/settings/rules/30695381)
s’appliquent aussi au compte administrateur `donsfak`. Aucune exception n’est configurée.

## Du changement à la fusion

1. Vérifier que `git status -sb` indique un répertoire propre. Actualiser `main` et créer une branche dédiée.
2. Modifier les fichiers, exécuter les [tests locaux](../README.md#tests-et-qualité) et faire relire le diff. Utiliser un commit par idée.
3. Pousser la branche et ouvrir une PR vers `main`. Décrire le changement, les tests et les limites.
4. Traiter les remarques et résoudre les fils de revue. Aucune approbation formelle n’est exigée pour le travail en solo.
5. Si la branche a pris du retard, intégrer la dernière version de `main` et attendre les nouveaux contrôles. Vérifier le dernier commit avant la fusion.
6. Après fusion, vérifier la suppression automatique de la branche source sur GitHub. Revenir sur `main`, exécuter `git pull --ff-only origin main`, puis `git fetch --prune origin`. La branche locale reste à supprimer séparément après vérification.

Exemple pour une modification de documentation, depuis la racine du dépôt :

```bash
git status -sb
git switch main
git pull --ff-only origin main
git switch -c docs/guide-installation
# Modifier le README, tester et relire le diff avant le commit.
git add README.md
git diff --cached --check
git commit -m "docs(installation): précise les prérequis"
git push -u origin HEAD
gh pr create --base main --fill
gh pr checks --required --watch
gh pr view --json mergeStateStatus,mergeable,headRefOid
```

## Contrôles obligatoires

Le [workflow CI](../.github/workflows/ci.yml) s’exécute sur les PR, lors des pushs sur
`main` et le lundi à 06 h UTC. Les trois contrôles GitHub Actions doivent réussir.

| Contrôle | Vérifications |
| --- | --- |
| `qualite` | Ruff, pytest et audit des dépendances Python avec pip-audit |
| `interface` | TypeScript, Vitest, compilation Vite et audit npm |
| `image` | Construction de l’image Docker sans publication |

En cas d’échec, ouvrir le journal du contrôle, corriger la cause et pousser le correctif.
Même si GitHub indique `MERGEABLE` (aucun conflit Git), les règles peuvent encore bloquer la fusion.
Vérifier aussi `mergeStateStatus` et les conversations ouvertes.

## Huit scénarios vérifiés

Les sept premiers essais ont été réalisés sur FaceGuard avec `main` au commit `f22bc11`.
La CI ne rejoue aucun des huit scénarios. Les états de fusion des PR #34 à #36 ont été relevés avant leur fermeture.

| N° | Scénario et méthode | Résultat observé |
| --- | --- | --- |
| 1 | [PR #34](https://github.com/donsfak/FaceGuard/pull/34) vers `main`, ajout d’un test pytest volontairement en échec | `qualite` en échec, 119 tests réussis. Les deux autres contrôles ont réussi. Fusion `BLOCKED`. |
| 2 | Push direct d’un commit vide sur `main` avec le compte administrateur | Refus `GH013`. GitHub exigeait une PR et les trois contrôles. |
| 3 | Tentative de réécriture avec `--force-with-lease` sur une branche temporaire protégée | Refus `GH013` de la réécriture. |
| 4 | Tentative de suppression de cette même branche protégée | Refus `GH013` de la suppression. |
| 5 | [PR #35](https://github.com/donsfak/FaceGuard/pull/35) avec trois commits de retard, sans conflit ni fil ouvert | `BEHIND` malgré la CI verte, puis `CLEAN` après actualisation et nouvelle CI verte. |
| 6 | [PR #36](https://github.com/donsfak/FaceGuard/pull/36) à jour avec une conversation ouverte et la CI verte | `BLOCKED`, puis `CLEAN` après résolution du fil sur le même commit. |
| 7 | [PR #37](https://github.com/donsfak/FaceGuard/pull/37) fusionnée entre deux branches temporaires sans option de suppression | La source a disparu de `git ls-remote --heads origin` avant le nettoyage manuel de la cible. |
| 8 | [Test Dependabot](#test-dependabot) dans un dépôt privé isolé avec `idna==3.14` | Alerte de sécurité, puis ouverture automatique par `dependabot[bot]` d’une PR proposant `idna==3.15`. |

Les PR #34 à #36 ont été fermées sans fusion. Pour les scénarios 3 et 4, les quatre règles
effectives de la branche temporaire ont été comparées à celles de `main` avant les essais.
Pour répéter ces opérations, utiliser exclusivement une branche jetable et limiter la copie
des règles à cette branche. Retirer uniquement la copie après les refus, puis supprimer la branche.

La suppression automatique est un réglage du dépôt distinct des règles de protection.
Après les essais, seule `main` subsistait sur GitHub, au même commit qu’avant les tests.

### Test Dependabot

Le scénario 8 vérifie la création d’une PR de sécurité lorsqu’un correctif existe.
Dans un dépôt privé indépendant de FaceGuard, les alertes et les mises à jour de sécurité
Dependabot ont été activées. Le seul fichier, `requirements.txt`, déclarait `idna==3.14`.
Aucune installation locale du paquet ni modification de FaceGuard n’a été nécessaire.

1. Le graphe de dépendances a indexé la version 3.14.
2. Dependabot a ouvert l’alerte nº 1 pour [CVE-2026-45409](https://github.com/advisories/GHSA-65pc-fj4g-8rjx).
3. Le compte `dependabot[bot]` a ouvert la PR nº 1 du dépôt de test. Le diff remplaçait
   uniquement `idna==3.14` par `idna==3.15` dans `requirements.txt`.

La PR a été fermée sans fusion. La branche de correction et le fichier ont été supprimés,
puis le dépôt a été archivé. Ce test confirme la détection et la proposition du correctif.
La compatibilité de la nouvelle version avec FaceGuard n’a pas été testée dans cet essai.
