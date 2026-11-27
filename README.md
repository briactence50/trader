# trader

Notifications de tickets CFD (entrée, SL, TP, volume) sur téléphone via ntfy. Aucun ordre n'est passé : le ticket est à saisir à la main dans xStation.

Le moteur (`trader-scanner`, `trader-entry`, `trader-exit`, `trader-timemachine`) vient de [day-trader-fr](https://github.com/dan-ai-lab/day-trader-fr), adaptation française par Dan AI Lab de [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) de Jake Schincariol, sous licence MIT (voir `LICENSE`). Il n'est pas modifié. `ci/pipeline.py` enchaîne les étapes et envoie la notification.

Un ticket part seulement si la simulation (10 000 fins de séance) et l'historique de 60 séances sont tous deux favorables. Ce sont des probabilités de modèle, pas une prévision ni un conseil financier. Actions américaines, prix Yahoo gratuits, parfois retardés.

Réglages dans `CFG` en tête de `ci/pipeline.py`. Le secret `NTFY_TOPIC` se règle dans Settings > Secrets and variables > Actions.
