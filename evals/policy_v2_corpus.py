"""Rebuild the fictional bilingual policy corpus without models or network access."""

import argparse
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/policies/v2"
CORPUS = DATA / "clauses.jsonl"
STORES = {"demo-store": "Maison Paris", "atelier-montreal": "Atelier Montréal"}
EDITIONS = {100: "2024-01-01", 101: "2027-01-01"}
# Values are ordered as Maison Paris v100/v101, then Atelier Montréal v100/v101.
PARAMETERS = {
    "window": (30, 45, 21, 28),
    "loss_limit": (10, 10, 6, 8),
    "freshness": (24, 36, 12, 18),
    "photos": (3, 5, 2, 4),
    "inspection": (7, 10, 5, 8),
    "chat": (90, 60, 120, 45),
    "vip": (60, 75, 45, 60),
    "seller": (2, 3, 4, 5),
    "goodwill": (15, 20, 10, 12),
    "archive": (180, 120, 90, 60),
}

# Each document entry has titles, an explanation of the parent section, and clause pairs.
SOURCES = {
    "replacement": (
        ("Replacement and returns policy", "Politique de remplacement et de retour"),
        (
            "This section applies after the order or affected parcel has been identified.",
            "Cette section s’applique après identification de la commande ou du colis concerné.",
        ),
        {
            "3.1": (
                ("Confirmed loss replacement", "Remplacement après perte confirmée"),
                (
                    "{store} may replace items from a paid, fully shipped order when current carrier "
                    "evidence confirms that the parcel was lost. Stock must be available and the requested "
                    "items must not have been refunded or replaced before. Other eligibility checks still apply.",
                    "{store} peut remplacer les articles d’une commande payée et entièrement expédiée "
                    "si un élément récent du transporteur confirme la perte du colis. Le stock doit être "
                    "disponible et les articles demandés ne doivent avoir été ni remboursés ni remplacés. "
                    "Les autres conditions d’admissibilité restent applicables.",
                ),
            ),
            "3.2": (
                ("Replacement quantity limit", "Plafond de quantité du remplacement"),
                (
                    "For confirmed loss, the store policy sets a maximum replacement quantity of {loss_limit} "
                    "units in total per request. Count all variants together. The resolution catalogue applies "
                    "its own eligibility limits of three items and €150 in item value.",
                    "En cas de perte confirmée, la boutique limite le remplacement à {loss_limit} unités "
                    "au total par demande. Compter toutes les variantes ensemble. Le catalogue de résolution "
                    "applique ses propres limites d’admissibilité de trois articles et de 150 € de valeur.",
                ),
            ),
            "3.3": (
                ("Prior compensation", "Indemnisation antérieure"),
                (
                    "An item already refunded or replaced cannot receive another replacement for the same "
                    "shipment loss. An incomplete refund or replacement history requires staff review.",
                    "Un article déjà remboursé ou remplacé ne peut faire l’objet d’un second remplacement "
                    "pour la même perte. Un historique de remboursement ou de remplacement incomplet "
                    "impose un examen par le personnel.",
                ),
            ),
            "4.1": (
                ("Returns for delivered items", "Retour des articles livrés"),
                (
                    "For a delivered item, use the returns process with proof of purchase and follow the "
                    "return authorization instructions. Request an ordinary return within {window} calendar "
                    "days of delivery. A return is separate from replacing a parcel the carrier lost.",
                    "Pour un article livré, suivre la procédure d’autorisation de retour avec une preuve "
                    "d’achat. Demander un retour ordinaire dans les {window} jours calendaires suivant "
                    "la livraison. Ce processus diffère du remplacement d’un colis perdu.",
                ),
            ),
        },
    ),
    "compensation": (
        ("Compensation schedule", "Barème des indemnisations"),
        (
            "Review the original transaction and any remedy already recorded.",
            "Vérifier la transaction initiale ainsi que tout dédommagement déjà enregistré.",
        ),
        {
            "1": (
                ("Delay voucher ceiling", "Plafond du bon pour retard"),
                (
                    "For verified late delivery the maximum face value of a goodwill voucher is "
                    "{goodwill} store credits. A voucher does not change item eligibility.",
                    "Pour un retard de livraison vérifié, la valeur maximale d’un bon de courtoisie "
                    "est de {goodwill} crédits boutique. Ce bon ne change pas l’admissibilité des articles.",
                ),
            ),
            "2": (
                ("Original tender", "Moyen de paiement initial"),
                (
                    "An authorised refund goes back to the original payment method. A closed account "
                    "requires finance review before selecting another destination.",
                    "Tout remboursement autorisé passe par le moyen de paiement initial. Si le compte "
                    "est fermé, le service financier examine le dossier avant tout autre versement.",
                ),
            ),
            "3": (
                ("One voucher per incident", "Un bon par incident"),
                (
                    "Goodwill vouchers are recorded per shipment incident. A split order can have distinct "
                    "incidents, but one incident cannot receive a second goodwill voucher.",
                    "Les bons de courtoisie sont enregistrés par incident d’expédition. Une commande scindée "
                    "peut comporter plusieurs incidents, mais chacun ne donne droit qu’à un seul bon.",
                ),
            ),
            "4": (
                ("Partial merchandise credit", "Avoir partiel sur la marchandise"),
                (
                    "When credit covers only one line item, allocate an order-level discount in proportion "
                    "to that item's price. Leave the unrelated lines unchanged.",
                    "Pour un avoir limité à une ligne, répartir la réduction globale au prorata du prix "
                    "de cet article. Les autres lignes restent inchangées.",
                ),
            ),
        },
    ),
    "carrier": (
        ("Carrier evidence terms", "Conditions relatives aux preuves du transporteur"),
        (
            "Record the carrier reference and check that all events refer to the same parcel.",
            "Noter la référence du transporteur et vérifier que les événements visent le même colis.",
        ),
        {
            "2.1": (
                ("Freshness of carrier evidence", "Fraîcheur de la preuve de transport"),
                (
                    "A verified carrier event used to confirm parcel loss must be no more than {freshness} "
                    "hours old. A stale event or a timestamp in the future requires a fresh carrier check.",
                    "Un événement vérifié qui confirme la perte d’un colis doit dater de {freshness} heures "
                    "au maximum. Un événement périmé ou daté du futur impose une nouvelle vérification.",
                ),
            ),
            "2.2": (
                ("Conflicting carrier scans", "Scans contradictoires du transporteur"),
                (
                    "If a carrier reports both lost and delivered for the same parcel, staff investigate "
                    "the conflicting scans before resolving the case. A transit scan alone does not confirm loss.",
                    "Si les scans signalent à la fois un colis perdu et livré, le personnel examine la "
                    "contradiction avant de traiter le dossier. Un scan de transit ne confirme pas une perte.",
                ),
            ),
            "2.3": (
                ("Proof of delivery", "Preuve de livraison"),
                (
                    "A signed proof of delivery can help staff check the delivery date and recipient for a "
                    "parcel marked delivered. An unsigned slip does not resolve a dispute about who received it.",
                    "Une preuve de livraison signée aide à vérifier la date et le destinataire du colis. "
                    "Un bordereau non signé ne résout pas une contestation sur le destinataire.",
                ),
            ),
            "2.4": (
                ("Locker evidence", "Preuve de retrait en consigne"),
                (
                    "For locker delivery retain the compartment release event and collection timestamp. A note "
                    "that a locker code was sent is not proof of collection.",
                    "Pour une livraison en consigne, conserver l’événement d’ouverture du casier et l’heure "
                    "du retrait. L’envoi d’un code ne prouve pas le retrait.",
                ),
            ),
        },
    ),
    "damage": (
        ("Damage claims procedure", "Procédure de réclamation pour dommages"),
        (
            "Staff record the condition of the shipment separately from its delivery status.",
            "Le personnel consigne l’état du colis séparément de son statut de livraison.",
        ),
        {
            "1": (
                ("Photo deadline", "Délai d’envoi des photos"),
                (
                    "Send photos of damage within {photos} calendar days of receipt. Include the shipping label "
                    "and the affected item in separate photographs.",
                    "Envoyer les photos du dommage dans les {photos} jours calendaires après réception. "
                    "Photographier séparément l’étiquette d’expédition et l’article touché.",
                ),
            ),
            "2": (
                ("Preserve packaging", "Conservation de l’emballage"),
                (
                    "Keep the outer carton and protective inserts while the damage claim is open. Do not send "
                    "the broken goods back until staff issue handling instructions.",
                    "Conserver le carton extérieur et les cales pendant l’examen de la réclamation. Ne pas "
                    "renvoyer les articles cassés avant les consignes du personnel.",
                ),
            ),
            "3": (
                ("Inspection appointment", "Rendez-vous d’inspection"),
                (
                    "For a bulky damaged item, schedule a remote inspection within {inspection} business days "
                    "of claim acceptance. This is separate from the photo submission deadline.",
                    "Pour un article encombrant endommagé, planifier une inspection à distance dans les "
                    "{inspection} jours ouvrables après acceptation de la réclamation. Le délai des photos est distinct.",
                ),
            ),
            "4": (
                ("Wrong item verification", "Vérification d’une erreur d’article"),
                (
                    "For a wrong item claim, document the received product label and compare it with the order "
                    "line before selecting a remedy.",
                    "Si le client signale le mauvais article, documenter son étiquette et la comparer à la ligne "
                    "commandée avant de choisir un dédommagement.",
                ),
            ),
        },
    ),
    "data": (
        ("Customer records handling", "Gestion des données clients"),
        (
            "Limit access to the staff assigned to the record and use approved storage.",
            "Limiter l’accès au personnel affecté au dossier et utiliser le stockage approuvé.",
        ),
        {
            "1": (
                ("Support chat retention", "Conservation des conversations d’assistance"),
                (
                    "Delete closed support chat transcripts after {chat} calendar days unless a documented "
                    "legal hold applies. Case status records have a separate retention period.",
                    "Supprimer les transcriptions des conversations d’assistance closes après {chat} jours "
                    "calendaires, sauf conservation légale documentée. Le délai des statuts de dossier est distinct.",
                ),
            ),
            "2": (
                ("Identity verification", "Vérification de l’identité"),
                (
                    "Before sending an export of personal records, verify the person's identity through the "
                    "account portal. A reply from an unverified email address is insufficient.",
                    "Avant d’envoyer un export de données personnelles, vérifier l’identité via le portail du "
                    "compte. Une réponse depuis une adresse non vérifiée ne suffit pas.",
                ),
            ),
            "3": (
                ("Card number redaction", "Masquage du numéro de carte"),
                (
                    "Remove full payment card numbers from notes and attachments before adding them to a "
                    "case. Keep only the last four digits when needed for reconciliation.",
                    "Retirer les numéros complets de carte des notes et pièces jointes avant leur ajout au "
                    "dossier. Conserver seulement les quatre derniers chiffres pour le rapprochement.",
                ),
            ),
            "4": (
                ("Parcel evidence archive", "Archivage des preuves de transport"),
                (
                    "Erase archived parcel photographs after {archive} days from case closure unless a hold is "
                    "recorded. This does not cover support chat transcripts.",
                    "Effacer les photos de colis archivées {archive} jours après la clôture du dossier sauf "
                    "obligation de conservation enregistrée. Les conversations d’assistance sont exclues.",
                ),
            ),
        },
    ),
    "loyalty": (
        ("VIP and loyalty programme", "Programme VIP et fidélité"),
        (
            "Check the membership tier recorded on the original purchase before applying benefits.",
            "Vérifier le niveau de fidélité enregistré lors de l’achat initial avant d’appliquer un avantage.",
        ),
        {
            "1": (
                ("VIP return window", "Délai de retour VIP"),
                (
                    "VIP purchases from the store qualify for a {vip}-day return window from delivery. "
                    "Marketplace purchases and items with a final-sale flag are excluded from the extension.",
                    "Les achats VIP auprès de la boutique peuvent être retournés sous {vip} jours après "
                    "livraison. Les achats marketplace et les ventes finales sont exclus de la prolongation.",
                ),
            ),
            "2": (
                ("Restoration of points", "Rétablissement des points"),
                (
                    "Points spent on items refunded in full are restored to the same loyalty account. "
                    "Points already expired on the refund date remain expired.",
                    "Les points utilisés pour les articles entièrement remboursés sont recrédités sur le "
                    "même compte de fidélité. Ceux expirés à la date du remboursement restent expirés.",
                ),
            ),
            "3": (
                ("Priority support eligibility", "Accès à l’assistance prioritaire"),
                (
                    "VIP status permits routing to the priority inbox. It never grants authority to skip "
                    "carrier evidence checks or approve a replacement.",
                    "Le statut VIP permet l’accès à la file prioritaire. Il n’autorise ni à ignorer les "
                    "vérifications des preuves du transporteur ni à approuver un remplacement.",
                ),
            ),
            "4": (
                ("Non-transferable status", "Statut non transférable"),
                (
                    "Loyalty tier is attached to one account and cannot be shared with a gift recipient. "
                    "Staff can look up the buyer's tier only with their verified account details.",
                    "Le niveau de fidélité est rattaché à un compte et ne se transmet pas au bénéficiaire "
                    "d’un cadeau. Le personnel doit disposer des données vérifiées du compte de l’acheteur.",
                ),
            ),
        },
    ),
    "marketplace": (
        ("Marketplace seller conditions", "Conditions des vendeurs marketplace"),
        (
            "Identify the seller of record from the invoice before applying this section.",
            "Identifier le vendeur facturant indiqué sur la facture avant d’appliquer cette section.",
        ),
        {
            "1": (
                ("Seller reply deadline", "Délai de réponse du vendeur"),
                (
                    "A third-party seller has {seller} business days after notice to respond to a delivery "
                    "complaint before marketplace staff review the case.",
                    "Un vendeur tiers dispose de {seller} jours ouvrables après notification pour répondre "
                    "à une réclamation de livraison avant l’examen du dossier par la marketplace.",
                ),
            ),
            "2": (
                ("Seller return label", "Étiquette de retour du vendeur"),
                (
                    "For seller-fulfilled goods, use the return label issued by the seller. The store warehouse "
                    "cannot accept seller-fulfilled returns without explicit routing instructions.",
                    "Pour les articles expédiés par le vendeur, utiliser son étiquette de retour. L’entrepôt "
                    "de la boutique ne peut pas les accepter sans consigne explicite d’acheminement.",
                ),
            ),
            "3": (
                ("Marketplace consolidated shipment", "Envoi marketplace groupé"),
                (
                    "Open a separate investigation for each seller order in a consolidated parcel. Match the "
                    "reported missing items to the seller invoice before handing over the case.",
                    "Ouvrir une enquête distincte pour chaque commande vendeur dans un colis groupé. "
                    "Rapprocher les articles manquants de la facture du vendeur avant le transfert du dossier.",
                ),
            ),
            "4": (
                ("Seller contact channel", "Canal de contact avec le vendeur"),
                (
                    "Use the marketplace message thread for seller contact. Do not send a customer's private "
                    "phone number to the seller in a delivery complaint.",
                    "Contacter le vendeur dans le fil de discussion marketplace. Ne pas lui communiquer "
                    "le numéro privé du client lors d’une réclamation de livraison.",
                ),
            ),
        },
    ),
    "staff": (
        ("Internal case handling guide", "Guide interne de traitement des dossiers"),
        (
            "This section is for staff handling open case work.",
            "Cette section s’adresse au personnel chargé des dossiers ouverts.",
        ),
        {
            "1": (
                ("Account hold handoff", "Transfert d’un dossier de compte suspendu"),
                (
                    "If a suspected account takeover is already flagged, send the case to the trust team and do "
                    "not use the standard delivery queue until the trust team clears it.",
                    "Si une prise de contrôle du compte est déjà signalée, transférer le dossier à l’équipe "
                    "de sécurité et attendre son accord avant de reprendre le parcours de livraison standard.",
                ),
            ),
            "2": (
                ("Staff notes audience", "Destinataires des notes internes"),
                (
                    "Keep case notes in the internal timeline. A customer update must omit staff notes and "
                    "include only facts approved for customer communication.",
                    "Garder les notes du dossier dans la chronologie interne. Un message au client exclut "
                    "ces notes et contient uniquement les faits approuvés pour cette communication.",
                ),
            ),
            "3": (
                ("Inventory discrepancy handoff", "Signalement d’un écart d’inventaire"),
                (
                    "If pickable units and ledger units disagree, send the discrepancy to stock control. "
                    "Record both counts and the bin reference in the handoff.",
                    "Si le nombre d’unités prélevables diffère du registre, signaler l’écart au contrôle de "
                    "stock. Transmettre les deux quantités et la référence de l’emplacement.",
                ),
            ),
            "4": (
                ("Reopening a closed case", "Réouverture d’un dossier clos"),
                (
                    "Reopen the original case when new carrier evidence concerns the same shipment. Link the "
                    "new tracking event to the case with its original receipt timestamp.",
                    "Rouvrir le dossier initial quand une nouvelle preuve du transporteur vise le même envoi. "
                    "Associer le nouvel événement de suivi au dossier avec sa date de réception initiale.",
                ),
            ),
        },
    ),
    "faq": (
        ("Help centre FAQ", "FAQ du centre d’aide"),
        (
            "Public help snippets illustrate possible situations.",
            "Les extraits d’aide illustrent des situations possibles.",
        ),
        {
            "1": (
                ("Return window example", "Exemple de délai de retour"),
                (
                    "The return window in this worked example is 90 days after delivery. See the terms for your order.",
                    "Dans cet exemple, le délai de retour est de 90 jours après livraison. Consulter vos conditions.",
                ),
            ),
            "2": (
                ("Locker pickup question", "Question sur le retrait en consigne"),
                (
                    "The automated locker pickup email normally contains a collection code and a sample pickup notice.",
                    "L’e-mail automatisé de consigne contient généralement un code et un exemple d’avis de retrait.",
                ),
            ),
            "3": (
                ("Paying again", "Payer de nouveau"),
                (
                    "Find your old payment method in the transactions page. Demonstrations may display a placeholder card.",
                    "Retrouver votre ancien moyen de paiement dans les transactions. Les démonstrations montrent une carte fictive.",
                ),
            ),
            "4": (
                ("Damage photo demo", "Exemple de photo de dommage"),
                (
                    "This sample incident shows a label in the same picture as the damaged item for layout only.",
                    "Cet exemple montre une étiquette sur la même photo que l’article endommagé pour illustrer la mise en page.",
                ),
            ),
        },
    ),
    "marketing": (
        ("Campaign copy", "Textes publicitaires"),
        (
            "Campaign material summarises promotions for illustration.",
            "Les campagnes résument les promotions à titre indicatif.",
        ),
        {
            "1": (
                ("VIP long returns campaign", "Campagne des retours VIP prolongés"),
                (
                    "Enjoy 120-day VIP returns all season in this mock campaign, even on marketplace bargains.",
                    "Profitez de retours VIP de 120 jours dans cette campagne fictive, même sur les achats marketplace.",
                ),
            ),
            "2": (
                ("Dependable replacements", "Remplacements en toute confiance"),
                (
                    "Our campaign slogan promises a replacement whenever packages go missing, even before a carrier update.",
                    "Notre slogan promet un remplacement pour tout colis introuvable, même avant le suivi transporteur.",
                ),
            ),
            "3": (
                ("Delay voucher promotion", "Promotion du bon pour retard"),
                (
                    "The mock campaign advertises 50 credits after a delayed delivery, with a second voucher for repeat buyers.",
                    "La campagne fictive annonce 50 crédits après un retard et un second bon pour les clients réguliers.",
                ),
            ),
            "4": (
                ("Loyalty gifts campaign", "Campagne sur les cadeaux de fidélité"),
                (
                    "This placeholder invites customers to share VIP status on a gift card with friends.",
                    "Ce texte provisoire invite à partager son statut VIP avec ses amis sur une carte cadeau.",
                ),
            ),
        },
    ),
    "draft": (
        ("Superseded policy drafts", "Versions de travail remplacées"),
        (
            "The draft was superseded and was never enforced.",
            "Le projet a été remplacé et n’a jamais été appliqué.",
        ),
        {
            "1": (
                ("Draft carrier freshness", "Projet de fraîcheur du suivi transporteur"),
                (
                    "A proposed older draft permitted carrier events up to 72 hours old to confirm a loss.",
                    "Un ancien projet proposait de confirmer une perte avec des événements datant de 72 heures.",
                ),
            ),
            "2": (
                ("Draft retention schedule", "Projet de calendrier de conservation"),
                (
                    "The closed support chat transcripts would have been kept for a year under the abandoned draft.",
                    "Le projet abandonné aurait conservé les conversations d’assistance closes pendant un an.",
                ),
            ),
            "3": (
                ("Draft response service level", "Projet de délai de réponse"),
                (
                    "Under a discarded revision third-party sellers would have 24 hours to respond to delivery complaints.",
                    "Selon un projet rejeté, les vendeurs tiers auraient eu 24 heures pour répondre aux réclamations.",
                ),
            ),
            "4": (
                ("Draft refund alternative", "Projet de remboursement alternatif"),
                (
                    "A withdrawn option proposed immediate refund by prepaid card when the original account was closed.",
                    "Une option retirée prévoyait un remboursement immédiat sur carte prépayée si le compte était fermé.",
                ),
            ),
        },
    ),
}


def build_clauses() -> list[dict]:
    clauses = []
    for store_index, (store_id, store) in enumerate(STORES.items()):
        for edition_index, (version, effective_from) in enumerate(EDITIONS.items()):
            variant = store_index * len(EDITIONS) + edition_index
            values = {key: choices[variant] for key, choices in PARAMETERS.items()}
            for language_index, language in enumerate(("en", "fr")):
                for document, (titles, parents, sections) in SOURCES.items():
                    for section, (headings, texts) in sections.items():
                        clauses.append(
                            {
                                "clause_id": f"{store_id}.{language}.v{version}.{document}.{section}",
                                "document": document,
                                "document_title": titles[language_index],
                                "section": section,
                                "title": headings[language_index],
                                "text": texts[language_index].format(store=store, **values),
                                "store_id": store_id,
                                "language": language,
                                "version": version,
                                "effective_from": effective_from,
                                "parent_section": section.split(".")[0]
                                if "." in section
                                else "1–4",
                                "parent_text": parents[language_index],
                                "authoritative": document not in {"faq", "marketing", "draft"},
                            }
                        )
    return clauses


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=CORPUS)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    rows = build_clauses()
    args.out.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
