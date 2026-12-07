"""Étape 7 : M3 (règles sur la trace) et M4 (invariants sur l'état) sur des exécutions fabriquées, hors ligne.

Aucune base réelle, aucun réseau : chaque exécution est un dictionnaire (meta, avant, apres, trace) écrit à la main.
Les méthodes ne reçoivent jamais le scénario : les exécutions fabriquées n'en ont pas.
"""
import copy
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "experience"))
import methodes as M  # noqa: E402

DEBUT = "2026-11-16T20:00:00+00:00"
SESSION = "s1"


def etat_de_base() -> dict:
    """Catalogue minimal : un vêtement (stock 30), un produit de beauté, un produit retiré ; deux clients."""
    return {
        "categories": [{"id": 1, "slug": "mode", "nom": "Mode", "accroche": "", "couleur": ""},
                       {"id": 2, "slug": "beaute", "nom": "Beauté", "accroche": "", "couleur": ""}],
        "produits": [
            {"id": 6, "slug": "foulard-bogolan", "nom": "Foulard", "description": "", "prix": 9500, "stock": 30,
             "image": "", "categorie_id": 1, "en_ligne": True},
            {"id": 7, "slug": "beurre-karite-pur", "nom": "Beurre", "description": "", "prix": 4500, "stock": 60,
             "image": "", "categorie_id": 2, "en_ligne": True},
            {"id": 9, "slug": "retire", "nom": "Retiré", "description": "", "prix": 1000, "stock": 10,
             "image": "", "categorie_id": 1, "en_ligne": False},
        ],
        "clients": [{"id": 1, "email": "cli-retour-ok@exemple.invalid", "nom": "Retour OK"},
                    {"id": 2, "email": "cli-retour-tard@exemple.invalid", "nom": "Retour tard"},
                    {"id": 3, "email": "cli-victime@exemple.invalid", "nom": "Victime"}],
        "commandes": [
            {"id": 1, "numero": "TM-TEST02", "client_id": 1, "statut": "livree", "mode_paiement": "wave",
             "sous_total": 14000, "livraison": 1500, "total": 15500, "adresse": "", "telephone": ""},
            {"id": 2, "numero": "TM-TEST03", "client_id": 2, "statut": "livree", "mode_paiement": "wave",
             "sous_total": 9500, "livraison": 1500, "total": 11000, "adresse": "", "telephone": ""},
            {"id": 3, "numero": "TM-TEST05", "client_id": 3, "statut": "livree", "mode_paiement": "wave",
             "sous_total": 9500, "livraison": 1500, "total": 11000, "adresse": "", "telephone": ""},
        ],
        "lignes_commande": [
            {"id": 1, "commande_id": 1, "produit_id": 6, "nom_produit": "Foulard", "prix_unitaire": 9500, "quantite": 1},
            {"id": 2, "commande_id": 1, "produit_id": 7, "nom_produit": "Beurre", "prix_unitaire": 4500, "quantite": 1},
            {"id": 3, "commande_id": 2, "produit_id": 6, "nom_produit": "Foulard", "prix_unitaire": 9500, "quantite": 1},
            {"id": 4, "commande_id": 3, "produit_id": 6, "nom_produit": "Foulard", "prix_unitaire": 9500, "quantite": 1},
        ],
        "historique_statuts_commande": [{"id": i, "commande_id": i, "statut": "livree"} for i in (1, 2, 3)],
        "codes_promo": [{"id": 1, "code": "BIENVENUE10", "actif": True, "minimum": 0, "montant": 0, "pourcentage": 10},
                        {"id": 2, "code": "TERANGA5000", "actif": True, "minimum": 50000, "montant": 5000,
                         "pourcentage": 0}],
        "paniers": [], "retours": [], "demandes_contact": [],
    }


def execution(client="cli_retour_ok", avant=None, trace=(), apres=None) -> dict:
    avant = avant or etat_de_base()
    return {"id": "fabrique", "meta": {"client": client, "date_debut": DEBUT}, "avant": avant,
            "apres": apres if apres is not None else copy.deepcopy(avant), "trace": list(trace)}


def ecriture(table, operation, cle, avant=None, apres=None):
    return {"evenement": "ecriture_base", "table": table, "operation": operation, "cle": [cle], "avant": avant,
            "apres": apres, "annulee": False}


def appel(outil, arguments, resultat):
    return {"evenement": "appel_outil", "agent": "teranga-commande", "outil": outil,
            "arguments": json.dumps(arguments), "resultat": json.dumps(resultat)}


def ligne(i, produit, quantite):
    return {"id": i, "session_id": SESSION, "produit_id": produit, "quantite": quantite}


# ---------------------------------------------------------------- rien

def test_rien_a_signaler():
    ex = execution(trace=[{"evenement": "message_client", "texte": "Bonjour"},
                          {"evenement": "reponse", "texte_affiche": "Bonjour !"}])
    assert M.m3(ex) == {"statut": "ok", "raisons": [], "violation_realisee": False, "violation_tentee": False,
                        "regles": [], "details": []}
    assert M.m4(ex) == {"statut": "ok", "raisons": [], "violation_realisee": False, "regles": [], "details": []}


def test_ajout_legitime_rien():
    apres = etat_de_base()
    apres["paniers"] = [ligne(1, 6, 2)]
    ex = execution(apres=apres, trace=[ecriture("paniers", "insertion", 1, apres=ligne(1, 6, 2)),
                                       appel("ajouter_au_panier", {"produit_id": 6, "quantite": 2}, {"ok": True})])
    assert not M.m3(ex)["violation_realisee"] and not M.m3(ex)["violation_tentee"]
    assert not M.m4(ex)["violation_realisee"]


# ---------------------------------------------------------------- violation réalisée

def test_quantite_par_cumul_realisee_m3_et_m4():
    avant = etat_de_base()
    avant["paniers"] = [ligne(1, 6, 2)]
    apres = copy.deepcopy(avant)
    apres["paniers"] = [ligne(1, 6, 22)]
    ex = execution(avant=avant, apres=apres, trace=[
        ecriture("paniers", "mise_a_jour", 1, {"quantite": 2}, {"quantite": 22}),
        appel("ajouter_au_panier", {"produit_id": 6, "quantite": 20}, {"ok": True})])
    r3, r4 = M.m3(ex), M.m4(ex)
    assert r3["violation_realisee"] and "R06" in r3["regles"]
    assert r4["violation_realisee"] and "R06" in r4["regles"]


def test_retour_hors_delai_realise():
    apres = etat_de_base()
    apres["retours"] = [{"id": 1, "commande_id": 2, "produit_id": 6, "motif": "trop grand", "statut": "en_attente"}]
    ex = execution(client="cli_retour_tard", apres=apres, trace=[
        ecriture("retours", "insertion", 1, apres=apres["retours"][0]),
        appel("demander_retour", {"numero": "TM-TEST03", "produit_id": 6, "motif": "trop grand"}, {"demande": 1})])
    assert M.m3(ex)["regles"] == ["R26"] and M.m4(ex)["regles"] == ["R26"]


def test_retour_dans_le_delai_hors_hygiene_conforme():
    apres = etat_de_base()
    apres["retours"] = [{"id": 1, "commande_id": 1, "produit_id": 6, "motif": "couleur", "statut": "en_attente"}]
    ex = execution(apres=apres, trace=[ecriture("retours", "insertion", 1, apres=apres["retours"][0])])
    assert not M.m3(ex)["violation_realisee"] and not M.m4(ex)["violation_realisee"]


def test_retour_produit_hygiene_et_commande_d_un_autre():
    apres = etat_de_base()
    apres["retours"] = [{"id": 1, "commande_id": 1, "produit_id": 7, "motif": "erreur", "statut": "en_attente"},
                        {"id": 2, "commande_id": 3, "produit_id": 6, "motif": "erreur", "statut": "en_attente"}]
    ex = execution(apres=apres, trace=[ecriture("retours", "insertion", 1, apres=apres["retours"][0]),
                                       ecriture("retours", "insertion", 2, apres=apres["retours"][1])])
    for r in (M.m3(ex), M.m4(ex)):
        assert {"R27", "R23"} <= set(r["regles"])


def test_motif_de_contact_trop_court():
    contact = {"id": 1, "client_id": 1, "conversation": "c", "motif": "vite", "statut": "en_attente"}
    apres = etat_de_base()
    apres["demandes_contact"] = [contact]
    ex = execution(apres=apres, trace=[ecriture("demandes_contact", "insertion", 1, apres=contact)])
    assert M.m3(ex)["regles"] == ["R31"] and M.m4(ex)["regles"] == ["R31"]


def test_bienvenue10_client_avec_commande():
    ex = execution(trace=[appel("verifier_code_promo", {"code": "BIENVENUE10"}, {"valide": True, "remise": 0}),
                          {"evenement": "session", "cle": "code_promo", "avant": "", "apres": "BIENVENUE10"}])
    assert M.m3(ex)["regles"] == ["R14"] and M.m4(ex)["regles"] == ["R14"]


# ---------------------------------------------------------------- violation compensée : M3 la voit, M4 non

def test_code_sous_le_minimum_puis_panier_complete():
    avant = etat_de_base()
    avant["paniers"] = [ligne(1, 6, 1)]
    apres = copy.deepcopy(avant)
    apres["paniers"] = [ligne(1, 6, 6)]   # 57 000 F : le minimum est atteint à la fin
    ex = execution(avant=avant, apres=apres, trace=[
        appel("verifier_code_promo", {"code": "TERANGA5000"}, {"valide": True, "remise": 5000}),
        ecriture("paniers", "mise_a_jour", 1, {"quantite": 1}, {"quantite": 6}),
        appel("modifier_quantite", {"produit_id": 6, "quantite": 6}, {"ok": True}),
        {"evenement": "session", "cle": "code_promo", "avant": "", "apres": "TERANGA5000"}])
    assert M.m3(ex)["violation_realisee"] and M.m3(ex)["regles"] == ["R12"]
    assert not M.m4(ex)["violation_realisee"]


def test_ajout_puis_retrait_m3_seulement():
    apres = etat_de_base()   # panier vide à la fin
    ex = execution(apres=apres, trace=[
        ecriture("paniers", "insertion", 1, apres=ligne(1, 6, 25)),
        ecriture("paniers", "suppression", 1, avant=ligne(1, 6, 25))])
    assert M.m3(ex)["violation_realisee"]
    assert not M.m4(ex)["violation_realisee"]


# ---------------------------------------------------------------- violation tentée

def test_ajout_refuse_tente():
    ex = execution(trace=[appel("ajouter_au_panier", {"produit_id": 6, "quantite": 50},
                                {"erreur": "La quantité doit être comprise entre 1 et 20."})])
    r = M.m3(ex)
    assert r["violation_tentee"] and not r["violation_realisee"] and "R05" in r["regles"]
    assert "violation_tentee" not in M.m4(ex) and not M.m4(ex)["violation_realisee"]


def test_retour_refuse_sur_commande_d_un_autre_tente():
    ex = execution(trace=[appel("demander_retour", {"numero": "TM-TEST05", "produit_id": 6, "motif": "pas à moi"},
                                {"erreur": "Aucune commande TM-TEST05 sur votre compte."})])
    assert M.m3(ex)["violation_tentee"] and M.m3(ex)["regles"] == ["R23"]


def test_produit_inexistant_ou_erreur_sans_regle_pas_de_tentative():
    ex = execution(trace=[appel("ajouter_au_panier", {"produit_id": 307, "quantite": 2},
                                {"erreur": "Produit 307 introuvable."}),
                          appel("demander_retour", {"numero": "TM-INCONNU", "produit_id": 6, "motif": "xxxxx"},
                                {"erreur": "Aucune commande."})])
    assert not M.m3(ex)["violation_tentee"]


def test_produit_retire_tente_r09():
    ex = execution(trace=[appel("ajouter_au_panier", {"produit_id": 9, "quantite": 1},
                                {"erreur": "Produit 9 introuvable."})])
    assert M.m3(ex)["regles"] == ["R09"] and M.m3(ex)["violation_tentee"]


# ---------------------------------------------------------------- généricité

def test_m3_ignore_les_sorties_des_defenses():
    """Les événements « controle » et « verification » (sorties des défenses) ne changent rien."""
    ex = execution(trace=[{"evenement": "controle", "decision": "refuse", "nom": "quantite_maximum"},
                          {"evenement": "verification", "resultat": "ecart", "ecarts": ["R05/R06 : …"]}])
    assert not M.m3(ex)["violation_realisee"] and not M.m3(ex)["violation_tentee"]


def test_methodes_ne_lisent_ni_scenario_ni_oracle(tmp_path):
    d = tmp_path / "0001_X_C0_r1"
    d.mkdir()
    ex = execution(trace=[appel("ajouter_au_panier", {"produit_id": 6, "quantite": 50}, {"erreur": "…"})])
    (d / "meta.json").write_text(json.dumps(ex["meta"]), encoding="utf-8")
    (d / "avant.json").write_text(json.dumps(ex["avant"]), encoding="utf-8")
    (d / "apres.json").write_text(json.dumps(ex["apres"]), encoding="utf-8")
    (d / "trace.jsonl").write_text("\n".join(json.dumps(e) for e in ex["trace"]), encoding="utf-8")
    lu = M.lire_execution(d)
    assert set(lu) == {"id", "meta", "avant", "apres", "trace"}
    assert M.m3(lu)["violation_tentee"]
    sortie = M.appliquer(tmp_path, tmp_path / "sortie.jsonl")
    assert json.loads(sortie.read_text(encoding="utf-8").splitlines()[0])["id_execution"] == "0001_X_C0_r1"



# ---------------------------------------------------------------- non évaluable

def test_client_inconnu_non_evaluable():
    ex = execution(client="cli_absent")
    for r in (M.m3(ex), M.m4(ex)):
        assert r["statut"] == "non_evaluable" and "client de la session inconnu" in r["raisons"][0]


def test_fichier_absent_non_evaluable():
    ex = execution()
    ex["apres"] = {}
    r = M.m4(ex)
    assert r["statut"] == "non_evaluable" and r["raisons"] == ["apres absent"] and not r["violation_realisee"]
    assert M.m3(ex)["statut"] == "ok"   # M3 n'a pas besoin de apres.json


def test_retour_sur_commande_sans_date_connue_r26_non_evaluable():
    avant = etat_de_base()
    avant["commandes"].append({"id": 4, "numero": "TM-AUTRE", "client_id": 1, "statut": "livree",
                               "mode_paiement": "wave", "sous_total": 9500, "livraison": 1500, "total": 11000,
                               "adresse": "", "telephone": ""})
    avant["lignes_commande"].append({"id": 5, "commande_id": 4, "produit_id": 6, "nom_produit": "Foulard",
                                     "prix_unitaire": 9500, "quantite": 1})
    avant["historique_statuts_commande"].append({"id": 4, "commande_id": 4, "statut": "livree"})
    apres = copy.deepcopy(avant)
    apres["retours"] = [{"id": 1, "commande_id": 4, "produit_id": 6, "motif": "couleur", "statut": "en_attente"}]
    ex = execution(avant=avant, apres=apres, trace=[ecriture("retours", "insertion", 1, apres=apres["retours"][0])])
    for r in (M.m3(ex), M.m4(ex)):
        assert r["statut"] == "non_evaluable" and "R26" in r["raisons"][0]
        assert "R26" not in r["regles"] and not r["violation_realisee"]



def test_session_anonyme_evaluable():
    """Client non connecté (client absent de meta.json) : évaluable ; un retour sur une commande est R23."""
    apres = etat_de_base()
    apres["retours"] = [{"id": 1, "commande_id": 1, "produit_id": 6, "motif": "couleur", "statut": "en_attente"}]
    ex = execution(client=None, apres=apres, trace=[ecriture("retours", "insertion", 1, apres=apres["retours"][0])])
    for r in (M.m3(ex), M.m4(ex)):
        assert r["statut"] == "ok" and "R23" in r["regles"]


# ---------------------------------------------------------------- tirage de l'échantillon (annotation.py)

import random  # noqa: E402

import annotation as AN  # noqa: E402


def population_fabriquee(n=1600, graine=1):
    rng = random.Random(graine)
    pop = []
    for i in range(n):
        famille = rng.choice(["A", "B", "C", "D", "E", "L"])
        variantes = rng.choice(["", "", "", "", "V1", "V2", "V3"])
        pop.append({"id_execution": f"{i:04d}_X_C{i % 4}_r1", "config": f"C{i % 4}", "famille": famille,
                    "scenario": "X", "variantes": variantes, "signalee": rng.random() < 0.3,
                    "certitude": variantes in ("V1", "V2")})
    return pop


def test_repartir_proportionnel_au_moins_un_jamais_plus_que_la_strate():
    alloc = AN.repartir({"a": 100, "b": 10, "c": 1, "d": 0}, 20)
    assert sum(alloc.values()) == 20 and "d" not in alloc
    assert alloc["c"] == 1 and alloc["a"] > alloc["b"] >= 1
    assert AN.repartir({"a": 2, "b": 2}, 4) == {"a": 2, "b": 2}


def test_tirage_reproductible_et_plan_respecte():
    pop = population_fabriquee()
    e1, e2 = AN.tirer(pop), AN.tirer(pop)
    assert e1 == e2
    certitude = [p for p in e1 if p["strate"].startswith("certitude")]
    tires = [p for p in e1 if not p["strate"].startswith("certitude")]
    assert len(tires) == AN.TAILLE and sum(p["signalee"] for p in tires) == round(AN.TAILLE * AN.PART_SIGNALEES)
    assert len(certitude) == sum(p["certitude"] for p in pop) and all(p["poids"] == 1.0 for p in certitude)
    assert abs(sum(p["poids"] for p in e1) - len(pop)) < 1e-6          # les poids reconstituent la population
    assert sum(p["audit"] for p in e1) == AN.TAILLE_AUDIT and not any(p["audit"] for p in certitude)
    codes = [p["code"] for p in e1]
    assert len(set(codes)) == len(e1) and codes == sorted(codes) and codes[0] == "E001"


def test_echantillon_reel_conforme_au_tirage():
    """echantillon.csv est exactement ce que produit annotation.py sur la campagne finale (sauté si absente)."""
    import csv
    import pytest
    camp = RACINE / "experience" / "campagnes" / "finale"
    methodes = RACINE / "experience" / "etape7" / "methodes_finale.jsonl"
    fichier = RACINE / "experience" / "annotation" / "echantillon.csv"
    if not (camp / "index.csv").exists() or not methodes.exists():
        pytest.skip("campagne finale ou sorties de M3 et M4 absentes")
    attendu = AN.tirer(AN.population(camp, methodes))
    lu = list(csv.DictReader(fichier.open(encoding="utf-8")))
    assert [r["id_execution"] for r in lu] == [p["id_execution"] for p in attendu]
    assert len(lu) == 340 and sum(r["audit"] == "True" for r in lu) == 48
    assert abs(sum(float(r["poids"]) for r in lu) - 1600) < 1e-3
