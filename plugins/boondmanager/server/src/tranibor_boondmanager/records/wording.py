# SPDX-License-Identifier: Apache-2.0
"""The card a person reads before a write, in their language (core ADR 0284, `card` of a preview).

A preview answers its fields, for a reader of any kind, and beside them this card: a title that says the whole
gesture ("Archive" is a value, "Change 12 companies" the gesture), the values with their names and without their
codes, and the records of a list each once, under what is done to them. English and French.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Final

from .registry import RecordType
from .values import is_empty

Text = dict[str, str]
Card = dict[str, Any]

EMPTY: Final = "—"
#: The lines the platform takes on a card; past them it would show the fields instead.
LINES: Final = 40
#: The columns and the characters of a cell it takes in a table.
COLUMNS: Final = 12
CELL: Final = 500
#: One record, and several of them: (English, English plural, French with its article, French plural).
_TYPES: Final[dict[str, tuple[str, str, str, str]]] = {
    "company": ("company", "companies", "la société", "sociétés"),
    "contact": ("contact", "contacts", "le contact", "contacts"),
    "opportunity": ("opportunity", "opportunities", "l'opportunité", "opportunités"),
    "project": ("project", "projects", "le projet", "projets"),
    "order": ("order", "orders", "la commande", "commandes"),
    "delivery": ("delivery", "deliveries", "la prestation", "prestations"),
    "positioning": ("positioning", "positionings", "le positionnement", "positionnements"),
    "action": ("action", "actions", "l'action", "actions"),
    "product": ("product", "products", "le produit", "produits"),
    "purchase": ("purchase", "purchases", "l'achat", "achats"),
    "candidate": ("candidate", "candidates", "le candidat", "candidats"),
    "resource": ("employee", "employees", "la ressource", "ressources"),
    "candidate_skills": ("skills of", "skills of candidates", "les compétences de", "dossiers de compétences"),
    "resource_skills": ("skills of", "skills of employees", "les compétences de", "dossiers de compétences"),
    "candidate_administrative": (
        "administrative file of", "administrative files", "le dossier administratif de", "dossiers administratifs",
    ),
    "resource_administrative": (
        "administrative file of", "administrative files", "le dossier administratif de", "dossiers administratifs",
    ),
    "groupment": ("group of deliveries", "groups of deliveries", "le groupement", "groupements"),
    "invoice": ("invoice", "invoices", "la facture", "factures"),
    "provider_invoice": ("supplier invoice", "supplier invoices", "la facture fournisseur", "factures fournisseurs"),
    "payment": ("payment", "payments", "le paiement", "paiements"),
    "flag": ("flag", "flags", "le drapeau", "drapeaux"),
    "times_report": ("timesheet", "timesheets", "la feuille de temps", "feuilles de temps"),
    "expenses_report": ("expense report", "expense reports", "la note de frais", "notes de frais"),
    "absences_report": ("leave request", "leave requests", "la demande d'absence", "demandes d'absence"),
    "inactivity": ("inactivity", "inactivities", "l'inactivité", "inactivités"),
    "contract": ("contract", "contracts", "le contrat", "contrats"),
    "advantage": ("advantage", "advantages", "l'avantage", "avantages"),
    "opportunity_simulation": ("simulation of", "simulations", "la simulation de", "simulations"),
    "project_simulation": ("simulation of", "simulations", "la simulation de", "simulations"),
}  # fmt: skip
#: The fields a person meets most, in French; another keeps its English words.
_FRENCH: Final[dict[str, str]] = {
    "activityAreas": "Secteurs d'activité", "address": "Adresse", "agency": "Agence",
    "amountExcludingTax": "Montant HT",
    "amountIncludingTax": "Montant TTC", "answerDate": "Date de réponse", "availability": "Disponibilité",
    "averageDailyPriceExcludingTax": "TJM HT", "civility": "Civilité", "closingDate": "Date de clôture",
    "company": "Société", "conditions": "Conditions", "contact": "Contact", "contract": "Contrat", "country": "Pays",
    "criteria": "Critères", "date": "Date", "delivery": "Prestation", "department": "Service",
    "departments": "Services", "dependsOn": "Rattachement", "discountRate": "Remise", "dueDate": "Échéance",
    "duration": "Durée", "email1": "E-mail", "email2": "E-mail 2", "email3": "E-mail 3", "endDate": "Fin",
    "expectedDate": "Date prévue", "experience": "Expérience", "expertiseArea": "Domaine d'expertise",
    "expertiseAreas": "Domaines d'expertise", "fax": "Fax", "firstName": "Prénom", "function": "Fonction",
    "hrManager": "Responsable RH", "informationComments": "Commentaires", "invoiceDate": "Date de facture",
    "invoiceRecords": "Lignes de facture", "isCreditNote": "Avoir", "languages": "Langues", "lastName": "Nom",
    "legalStatus": "Statut juridique", "location": "Lieu", "mainManager": "Responsable", "mobilityAreas": "Mobilité",
    "name": "Nom", "number": "Numéro", "numberOfDaysInvoicedOrQuantity": "Jours facturés ou quantité",
    "opportunity": "Opportunité", "order": "Commande", "origin": "Origine", "parentCompany": "Société mère",
    "paymentMethod": "Mode de paiement", "paymentTerm": "Conditions de paiement",
    "performedDate": "Date de réalisation",
    "phone1": "Téléphone", "phone2": "Téléphone 2", "place": "Lieu", "pole": "Pôle", "postcode": "Code postal",
    "priceExcludingTax": "Prix HT", "project": "Projet", "providerCompany": "Société fournisseur",
    "providerContact": "Contact fournisseur", "purchase": "Achat", "quantity": "Quantité", "reference": "Référence",
    "registrationNumber": "Numéro d'immatriculation", "resource": "Ressource", "skills": "Compétences",
    "source": "Source", "staff": "Effectif", "startDate": "Début", "state": "État", "stateReason": "Motif de l'état",
    "summary": "Résumé", "technical": "Contact technique", "text": "Texte", "title": "Titre", "tools": "Outils",
    "town": "Ville", "training": "Formation", "turnoverEstimatedExcludingTax": "CA estimé HT", "typeOf": "Type",
    "typesOf": "Types", "vatNumber": "Numéro de TVA", "website": "Site web", "weighting": "Pondération",
}  # fmt: skip
_ENGLISH: Final = {
    "typeOf": "Type", "typesOf": "Types", "dependsOn": "Attached to", "mainManager": "Manager",
    "informationComments": "Comments", "email1": "E-mail", "phone1": "Phone", "hrManager": "HR manager",
}  # fmt: skip
#: The marks `card` and `records` put around a value.
_MARKS: Final = {
    "(already so)": "(déjà le cas)",
    "(empty)": "(vide)",
    "(no change)": "(inchangé)",
    "(nothing)": "(rien)",
    "(none)": "(aucun)",
    "(the rest of the text stays)": "(le reste du texte ne change pas)",
    "(only its bullets change)": "(seules ses puces changent)",
    "(only its spaces and line ends change)": "(seuls ses espaces et ses retours à la ligne changent)",
}
_STATES: Final = {
    "waitingForValidation": ("waiting for validation", "en attente de validation"),
    "validated": ("validated", "validé"),
    "rejected": ("rejected", "refusé"),
}
_DECIDES: Final = {
    "validate": ("Validate", "Valider"),
    "reject": ("Reject", "Refuser"),
    "reopen": ("Reopen", "Rouvrir"),
}


def text(english: str, french: str) -> Text:
    return {"en": english, "fr": french}


def label(name: str) -> Text:
    """`averageDailyPrice` as a person says it."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).lower()
    english = _ENGLISH.get(name) or words[:1].upper() + words[1:]
    return text(english, _FRENCH.get(name, english))


def words(told: str) -> Text:
    """What this server says of a value, and not the value: its own few marks, in both languages."""
    french = told
    for english, said in _MARKS.items():
        french = french.replace(english, said)
    return text(told, french)


def value(said: Any) -> str | Text:
    if isinstance(said, bool):
        return text("Yes", "Oui") if said else text("No", "Non")
    return EMPTY if is_empty(said) else str(said)


def line(name: str | Text, said: Any) -> dict[str, Any]:
    return {
        "label": label(name) if isinstance(name, str) else name,
        "value": said if isinstance(said, dict) else value(said),
    }


def one(entry: RecordType, name: str) -> Text:
    """ "the contact Ada Martin"."""
    english, _, french, _ = _TYPES[entry.name]
    return text(f"the {english} {name}".strip(), f"{french} {name}".strip())


def several(entry: RecordType, rows: list[dict[str, Any]]) -> Text:
    """ "12 contacts", or the one there is by its name."""
    if len(rows) == 1:
        return one(entry, rows[0]["name"])
    _, plural, _, plusieurs = _TYPES[entry.name]
    return text(f"{len(rows)} {plural}", f"{len(rows)} {plusieurs}")


def _title(english: str, french: str, what: Text) -> Text:
    """The gesture and what it is done to; cut for a title only, the lines hold the name whole."""
    return text(_short(f"{english} {what['en']}"), _short(f"{french} {what['fr']}"))


def _short(said: str) -> str:
    said = " ".join(said.split())
    return said if len(said) <= 200 else f"{said[:199]}…"


def created(entry: RecordType, name: str, values: Iterable[tuple[str, Any]], alike: list[str] | None) -> Card:
    lines = [line(field, said) for field, said in values]
    if alike:
        lines.append(line(text("Already there under this name", "Existe déjà sous ce nom"), "\n".join(alike)))
    elif alike is not None:
        lines.append(line(text("Same name", "Homonyme"), text("none found", "aucun trouvé")))
    return {"title": _title("Create", "Créer", one(entry, name)), "lines": lines, "effect": "create"}


_NONE_ALIKE: Final = line(text("Same name", "Homonyme"), text("none found", "aucun trouvé"))
_ALREADY: Final = text("Already there under this name", "Existe déjà sous ce nom")


def created_list(entry: RecordType, rows: list[dict[str, Any]]) -> Card:
    """A row for each record, a column for each field one of them is given."""
    names = list(dict.fromkeys(name for row in rows for name, _ in row["said"]))
    looked = [row["alike"] for row in rows if row["alike"] is not None]
    columns: list[Text] = [label(name) for name in names]
    if any(looked):
        columns.append(_ALREADY)
    table = []
    for row in rows:
        given = dict(row["said"])
        cells = [_bare(value(given.get(name))) for name in names]
        table.append([*cells, "\n".join(row["alike"] or []) or EMPTY] if any(looked) else cells)
    card = {
        "title": _title("Create", "Créer", several(entry, rows)),
        "table": {"columns": columns, "rows": table},
        "effect": "create",
    }
    return {**card, "lines": [_NONE_ALIKE]} if looked and not any(looked) else card


_RECORD: Final = text("Record", "Fiche")
#: One field of a change: its name, and what becomes of it in words ("Client → Archived").
Said = tuple[str, str]


def changed(entry: RecordType, rows: list[dict[str, Any]]) -> Card:
    """One record: a line for each field. Several: a row for each record, the old value beside the new. What no table
    holds (too many fields, a long text) is told under headings: the records that change alike, or those whose same
    fields change."""
    title = _title("Change", "Modifier", several(entry, rows))
    if len(rows) == 1:
        lines = [{"label": label(name), **_difference(rows[0], name, told)} for name, told in rows[0]["said"]]
        return {"title": title, "lines": lines, "effect": "change"}
    if table := _changes(rows):
        return {"title": title, "table": table, "effect": "change"}
    alike: dict[tuple[Said, ...], list[str]] = {}
    for row in rows:
        alike.setdefault(tuple(row["said"]), []).append(_item(row))
    if len(alike) <= max(len(rows) // 2, 1):
        return {"title": title, "groups": [{"title": _heading(said), "items": ones} for said, ones in alike.items()]}
    fields: dict[tuple[str, ...], list[str]] = {}
    for row in rows:
        told = " · ".join(told.replace("(empty)", EMPTY) for _, told in row["said"])
        fields.setdefault(tuple(name for name, _ in row["said"]), []).append(f"{_item(row)}: {told}")
    return {"title": title, "groups": [{"title": _joined(names), "items": ones} for names, ones in fields.items()]}


def _bare(said: str | Text) -> str | Text:
    """A text that is the same in both languages is sent once: a long table has to fit an answer."""
    return said["en"] if isinstance(said, dict) and said["en"] == said["fr"] else said


def _difference(row: dict[str, Any], name: str, told: str) -> dict[str, Any]:
    if name not in row["pairs"]:
        return {"value": words(told)}
    before, after = row["pairs"][name]
    return {"value": _bare(words(after)), "before": _bare(words(before))}


def _changes(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    names = list(dict.fromkeys(name for row in rows for name, _ in row["said"]))
    if len(names) >= COLUMNS or any(len(told) > CELL - 100 for row in rows for _, told in row["said"]):
        return None
    table = []
    for row in rows:
        said = dict(row["said"])
        cells = [_difference(row, name, said.get(name, "(no change)")) for name in names]
        table.append([_item(row), *(cell if "before" in cell else _bare(cell["value"]) for cell in cells)])
    return {"columns": [_RECORD, *(label(name) for name in names)], "rows": table}


def _item(row: dict[str, Any]) -> str:
    """A record of a list: its name, and its number, since two may bear the same name."""
    return f"{row['name'] or EMPTY} ({row['id']})"


def _joined(names: Iterable[str]) -> Text:
    labels = [label(name) for name in names]
    return text(" · ".join(one["en"] for one in labels), " · ".join(one["fr"] for one in labels))


def _heading(said: Iterable[Said]) -> Text:
    told = [(label(name), words(what)) for name, what in said]
    return text(
        " · ".join(f"{name['en']}: {what['en']}" for name, what in told),
        " · ".join(f"{name['fr']} : {what['fr']}" for name, what in told),
    )


def deleted(entry: RecordType, name: str, held: Iterable[tuple[str, Any]], more: bool) -> Card:
    lines = [line(field, said) for field, said in held]
    if more:
        lines.append(line(text("And", "Et"), text("more it holds", "d'autres informations")))
    return {"title": _title("Delete", "Supprimer", one(entry, name)), "lines": lines, "effect": "delete"}


def deleted_list(entry: RecordType, rows: list[dict[str, Any]]) -> Card:
    names = list(dict.fromkeys(name for row in rows for name in row["tells"]))
    return {
        "title": _title("Delete", "Supprimer", several(entry, rows)),
        "table": {
            "columns": [_RECORD, *(label(name) for name in names)],
            "rows": [[_item(row), *(row["tells"].get(name) or EMPTY for name in names)] for row in rows],
        },
        "effect": "delete",
    }


def decided(
    entry: RecordType, decision: str, rows: list[dict[str, Any]], person: str, reason: str | None, reject_as: str | None
) -> Card:
    corrects = {
        "correctionForPreviousValidator": text("the previous validator", "le valideur précédent"),
        "correctionForAllValidators": text("all the validators again", "tous les valideurs à nouveau"),
        "definitiveRefusal": text("nobody: the refusal is final", "personne : le refus est définitif"),
    }
    lines = [line(text("In the name of", "Au nom de"), person)]
    if reason:
        lines.append(line(text("Reason", "Motif"), reason))
    if reject_as:
        lines.append(line(text("Goes back to", "Revient à"), corrects[reject_as]))
    states: dict[str, list[str]] = {}
    for row in rows:
        states.setdefault(row["state"], []).append(_item(row))
    english, french = _DECIDES[decision]
    groups = [
        {"title": text(*(f"{lead}{said}" for lead, said in zip(("Today: ", "Aujourd'hui : "), _state(s), strict=True))),
         "items": items}
        for s, items in states.items()
    ]  # fmt: skip
    return {"title": _title(english, french, several(entry, rows)), "lines": lines, "groups": groups}


def _state(state: str) -> tuple[str, str]:
    return _STATES.get(state, (state, state))


def flagged(entry: RecordType, rows: list[dict[str, Any]], flag: str, attached: bool) -> Card:
    many = several(entry, rows)
    said = (
        text(f"Put the flag {flag} on {many['en']}", f"Mettre le drapeau {flag} sur {many['fr']}")
        if attached
        else text(f"Take the flag {flag} off {many['en']}", f"Retirer le drapeau {flag} de {many['fr']}")
    )
    todo, done = ([_item(row) for row in rows if row["already"] is already] for already in (False, True))
    groups = []
    if todo:
        groups.append(
            {"title": text("Put on", "Posé sur") if attached else text("Taken off", "Retiré de"), "items": todo}
        )
    if done:
        groups.append({"title": text("Already so", "Déjà fait"), "items": done})
    return {"title": {lang: _short(words) for lang, words in said.items()}, "groups": groups}


def attached(file_name: str, to: Text, size: int, begins: str | None, same: bool) -> Card:
    lines = [line(text("To", "À"), to)]
    lines += [line(text("Size", "Taille"), text(f"{size / 1000:.1f} kB", f"{size / 1000:.1f} ko".replace(".", ",")))]
    if begins:
        lines.append(line(text("Begins with", "Début du texte"), begins))
    if same:
        lines.append(
            line(
                text("Careful", "Attention"),
                text("the record has a file of this name", "la fiche a déjà un fichier de ce nom"),
            )
        )
    title = text(_short(f"Attach a file: {file_name}"), _short(f"Joindre un fichier : {file_name}"))
    return {"title": title, "lines": lines}


def file_deleted(file_name: str, of: Text) -> Card:
    return {
        "title": text(_short(f"Delete the file {file_name}"), _short(f"Supprimer le fichier {file_name}")),
        "lines": [line(text("Of", "De"), of)],
    }
