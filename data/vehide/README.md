# VehiDE - dataset principal

VehiDE est le dataset recommande pour l'agent d'evaluation des dommages automobiles.

## Source

- Page Kaggle : https://www.kaggle.com/datasets/hendrichscullen/vehide-dataset-automatic-vehicle-damage-detection
- Taille indiquee sur la page : environ 2.35 GB
- Contenu indique : 13 945 photos haute resolution, plus de 32 000 instances annotees et fichiers JSON de regions
- Licence indiquee sur la page : Apache 2.0

Les equipes doivent verifier la licence et citer la source dans leur presentation. Ne pas commiter les images dans ce depot.

## Installation locale

### Option A : interface Kaggle

1. Ouvrir la page du dataset.
2. Cliquer sur `Download`.
3. Extraire l'archive dans ce dossier `data/raw/vehide/`.

### Option B : Kaggle CLI

Apres avoir configure l'acces Kaggle localement :

```powershell
kaggle datasets download -d hendrichscullen/vehide-dataset-automatic-vehicle-damage-detection -p data/raw/vehide --unzip
```

La configuration Kaggle et les jetons restent locaux et ne doivent jamais etre ajoutes au depot.

## Structure attendue

La page du dataset fournit notamment un dossier d'images et des fichiers d'annotations JSON. Les noms exacts peuvent evoluer ; adaptez le chemin dans votre code plutot que de renommer les donnees originales.

Exemple de configuration :

```text
data/raw/vehide/
  image/image/
  validation/validation/
  0Train_via_annos.json
  0Val_via_annos.json
```

## Regle de demonstration

Le cas `data/sample-claim/` reste le jeu minimal de demonstration, afin que le prototype fonctionne meme sans telecharger VehiDE. VehiDE sert ensuite a entrainer, tester ou mesurer l'agent de vision.