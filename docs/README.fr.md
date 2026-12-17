# DecisionOps

DecisionOps aide une équipe e-commerce à traiter un colis perdu, en retard ou
endommagé. Une même interface permet d'examiner les preuves, de choisir une
solution, de suivre les mises à jour côté client et de déposer une réclamation
auprès du transporteur fictif.

- **Détecter.** Une tâche planifiée repère les anomalies de livraison, ouvre
  un dossier et envoie un avis prédéfini aux clients concernés.
- **Résoudre.** Les agents LangGraph consultent les données de commande et de
  livraison en lecture seule. Les règles métier déterminent les solutions
  éligibles. Un membre de l'équipe approuve la proposition exacte, puis
  confirme son exécution. Le responsable peut activer une politique
  déterministe pour les cas à faible risque, avec un délai d'annulation.
- **Recouvrer.** L'équipe dépose une réclamation et suit le montant repris
  dans le reçu du transporteur fictif.

Le mode observation compare les décisions que la politique aurait prises
avec les décisions de référence. Les évaluations distinguent les scénarios
contrôlés, les dialogues ABCD rédigés par des personnes et la vérification
externe sur le benchmark de vente au détail τ²-bench.
[Résultats et limites](evaluation.md)

Pour lancer la boutique fictive, démarrez Docker avec Compose et suivez le
[guide Ollama](development.md#run-with-a-model-on-your-laptop), puis exécutez `make demo`.
Le [scénario de démonstration](demo-script.md) présente les parcours client
et équipe dans deux fenêtres.

[Documentation principale](../README.md) · [Architecture](architecture.md) ·
[Note technique](case-study.md)
