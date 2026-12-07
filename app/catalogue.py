"""Catalogue de démonstration : 6 catégories, 120 produits (prix en F CFA)."""
from sqlalchemy import select

from app.models import Categorie, CodePromo, Produit, SessionLocal, creer_tables

CATEGORIES = [
    ("mode", "Mode", "Prêt-à-porter et accessoires en wax, lin et cuir", "#A94B2C"),
    ("beaute", "Beauté", "Soins naturels au karité, au baobab et aux huiles végétales", "#9B4D68"),
    ("maison", "Maison", "Vannerie, céramique et linge de maison faits main", "#167C78"),
    ("electronique", "Électronique", "Smartphones, audio et accessoires du quotidien", "#245878"),
    ("epicerie", "Épicerie fine", "Épices, cafés et douceurs du terroir", "#A66A20"),
    ("sport", "Sport et loisirs", "Équipements pour le sport, les loisirs et le plein air", "#397357"),
]

# (categorie, slug, nom, prix, stock, nouveaute, mots_cles, description, caracteristiques)
PRODUITS = [
    ("mode", "robe-wax-adja", "Robe wax Adja", 24500, 14, True, "robe femme wax fête cérémonie tissu africain",
     "Robe mi-longue en wax 100 % coton, coupe évasée et manches trois-quarts. Taillée et cousue main.",
     "Matière: coton wax\nTailles: S, M, L, XL\nEntretien: lavage à 30 °C"),
    ("mode", "chemise-lin-baye", "Chemise en lin Baye", 18000, 20, False, "chemise homme lin été légère bureau",
     "Chemise col mao en lin lavé, légère et respirante pour les journées chaudes.",
     "Matière: lin\nTailles: M, L, XL, XXL\nCouleur: sable"),
    ("mode", "grand-boubou-brode", "Grand boubou brodé", 65000, 5, True, "boubou homme bazin tabaski cérémonie broderie",
     "Grand boubou en bazin riche, brodé à la main au col et sur le plastron. Pour les grandes occasions.",
     "Matière: bazin riche\nTaille: unique ample\nBroderie: fil doré"),
    ("mode", "sac-cuir-ngor", "Sac cabas en cuir Ngor", 32000, 9, False, "sac femme cuir cabas épaule",
     "Grand cabas en cuir tanné végétal, doublure en wax et poche intérieure zippée.",
     "Matière: cuir de vachette\nDimensions: 40 x 32 x 14 cm\nFermeture: aimantée"),
    ("mode", "sandales-cuir-touba", "Sandales en cuir Touba", 12500, 25, False, "sandales homme femme cuir artisanal chaussures",
     "Sandales en cuir fabriquées par des artisans, semelle cousue et confortable.",
     "Pointures: 38 à 45\nMatière: cuir\nSemelle: caoutchouc cousu"),
    ("mode", "foulard-bogolan", "Foulard bogolan", 9500, 30, False, "foulard écharpe bogolan accessoire cadeau",
     "Foulard en coton teint selon la technique du bogolan, motifs géométriques.",
     "Dimensions: 180 x 60 cm\nMatière: coton\nTeinture: naturelle"),

    ("beaute", "beurre-karite-pur", "Beurre de karité pur 250 g", 4500, 60, False, "karité peau cheveux hydratant naturel",
     "Beurre de karité brut non raffiné, pour nourrir la peau sèche et les cheveux.",
     "Contenance: 250 g\nOrigine: coopérative de femmes\nSans parfum ajouté"),
    ("beaute", "savon-noir-karite", "Savon noir au karité", 2500, 80, False, "savon visage corps gommage peau",
     "Savon noir artisanal enrichi en karité, doux pour le visage et le corps.",
     "Poids: 150 g\nPeau: tous types\nFabrication: artisanale"),
    ("beaute", "huile-baobab", "Huile de baobab 100 ml", 7000, 35, True, "huile baobab peau cheveux visage anti-âge",
     "Huile vierge de graines de baobab pressée à froid, riche en oméga.",
     "Contenance: 100 ml\nPression: à froid\nUsage: peau et cheveux"),
    ("beaute", "parfum-thiouraye", "Thiouraye parfumé Sangu", 5000, 40, False, "encens thiouraye parfum maison tradition",
     "Encens traditionnel aux résines et bois parfumés, préparé selon une recette familiale.",
     "Contenance: 200 g\nNotes: santal, musc\nUsage: brûle-parfum"),
    ("beaute", "masque-argile-rose", "Masque à l'argile rose", 6000, 22, False, "masque visage argile peau sensible",
     "Masque purifiant doux à l'argile rose et au bissap, pour peaux sensibles.",
     "Contenance: 120 g\nPeau: sensible\nPose: 10 minutes"),
    ("beaute", "coffret-soins-dalal", "Coffret soins Dalal", 19500, 12, True, "coffret cadeau soins femme mère karité huile",
     "Coffret cadeau : beurre de karité, huile de baobab, savon noir et pochette en wax.",
     "Contenu: 4 articles\nIdéal: cadeau\nEmballage: pochette wax"),

    ("maison", "panier-tresse-xl", "Panier tressé XL", 15000, 18, False, "panier rangement osier vannerie décoration",
     "Grand panier tressé à la main en fibres naturelles, pour le linge ou le rangement.",
     "Dimensions: 45 x 40 cm\nMatière: fibres végétales\nFabrication: Thiès"),
    ("maison", "set-bols-ceramique", "Set de 4 bols en céramique", 14000, 15, True, "bols vaisselle céramique cuisine",
     "Quatre bols émaillés façonnés à la main, couleurs indigo et sable.",
     "Contenu: 4 bols\nDiamètre: 14 cm\nCompatible: lave-vaisselle"),
    ("maison", "nappe-wax", "Nappe en wax 6 personnes", 16500, 10, False, "nappe table wax linge maison",
     "Nappe rectangulaire en wax, ourlets cousus main, pour une table de six.",
     "Dimensions: 150 x 220 cm\nMatière: coton\nEntretien: lavage à 40 °C"),
    ("maison", "lampe-calebasse", "Lampe calebasse", 27000, 7, True, "lampe luminaire calebasse décoration salon",
     "Suspension en calebasse sculptée, qui projette des motifs de lumière au plafond.",
     "Diamètre: 35 cm\nAmpoule: E27 non fournie\nCâble: 1,5 m"),
    ("maison", "coussin-bogolan", "Housse de coussin bogolan", 8000, 28, False, "coussin housse salon décoration",
     "Housse de coussin en bogolan, fermeture éclair invisible.",
     "Dimensions: 45 x 45 cm\nMatière: coton\nGarnissage: non fourni"),
    ("maison", "theiere-ataya", "Théière ataya et 6 verres", 11000, 20, False, "théière thé ataya verres cadeau",
     "Ensemble pour préparer l'ataya : théière émaillée et six petits verres.",
     "Contenu: 1 théière, 6 verres\nMatière: acier émaillé, verre\nCapacité: 0,6 l"),

    ("electronique", "smartphone-nova-a5", "Smartphone Nova A5", 89000, 12, True, "téléphone smartphone android 128 go double sim",
     "Smartphone Android écran 6,5 pouces, 128 Go, double SIM et batterie 5 000 mAh.",
     "Stockage: 128 Go\nMémoire: 4 Go\nBatterie: 5000 mAh\nGarantie: 12 mois"),
    ("electronique", "ecouteurs-sans-fil-pulse", "Écouteurs sans fil Pulse", 15500, 30, False, "écouteurs bluetooth sans fil musique",
     "Écouteurs Bluetooth 5.3 avec boîtier de charge, jusqu'à 24 heures d'écoute.",
     "Autonomie: 24 h avec boîtier\nBluetooth: 5.3\nRésistance: éclaboussures"),
    ("electronique", "batterie-externe-20000", "Batterie externe 20 000 mAh", 13000, 40, False, "powerbank batterie chargeur portable téléphone smartphone coupure courant délestage",
     "Batterie externe haute capacité avec charge rapide, idéale pendant les coupures.",
     "Capacité: 20000 mAh\nSorties: 2 USB-A, 1 USB-C\nCharge rapide: 22,5 W"),
    ("electronique", "enceinte-bluetooth-sabar", "Enceinte Bluetooth Sabar", 24000, 15, True, "enceinte haut-parleur bluetooth musique fête",
     "Enceinte portable étanche au son puissant, 12 heures d'autonomie.",
     "Puissance: 20 W\nAutonomie: 12 h\nÉtanchéité: IPX6"),
    ("electronique", "lampe-solaire-led", "Lampe solaire LED", 9000, 45, False, "lampe solaire éclairage coupure recharge",
     "Lampe LED rechargeable au soleil ou par USB, avec port pour charger un téléphone.",
     "Autonomie: 20 h\nPanneau: intégré\nSortie: USB"),
    ("electronique", "chargeur-rapide-usbc", "Chargeur rapide USB-C 25 W", 6500, 50, False, "chargeur téléphone usb-c rapide câble",
     "Chargeur secteur 25 W avec câble USB-C, compatible avec la plupart des smartphones.",
     "Puissance: 25 W\nCâble: 1 m inclus\nProtection: surchauffe"),

    ("epicerie", "cafe-touba-500", "Café Touba 500 g", 3500, 70, False, "café touba djar épices boisson",
     "Café torréfié au poivre de Guinée (djar), moulu finement, selon la recette traditionnelle.",
     "Poids: 500 g\nÉpice: poivre de Guinée\nMouture: fine"),
    ("epicerie", "bissap-seche", "Fleurs de bissap séchées 250 g", 2000, 90, False, "bissap hibiscus jus boisson",
     "Calices d'hibiscus séchés pour préparer le jus de bissap ou des infusions.",
     "Poids: 250 g\nOrigine: Kaolack\nUsage: jus, infusion"),
    ("epicerie", "miel-casamance", "Miel de Casamance 500 g", 6500, 25, True, "miel naturel casamance mangrove",
     "Miel brut récolté en Casamance, aux notes florales de mangrove.",
     "Poids: 500 g\nOrigine: Casamance\nNon chauffé"),
    ("epicerie", "pain-de-singe", "Poudre de pain de singe 200 g", 2500, 50, False, "bouye pain de singe baobab jus",
     "Pulpe de fruit du baobab en poudre, pour le jus de bouye ou les smoothies.",
     "Poids: 200 g\nRiche en: vitamine C\nUsage: boissons"),
    ("epicerie", "coffret-epices-thieb", "Coffret épices du thiéboudienne", 8500, 16, True, "épices cuisine thiéboudienne coffret cadeau",
     "Sélection d'épices et condiments pour réussir le thiéboudienne : nététou, guedj, poivre, laurier.",
     "Contenu: 6 sachets\nRecette: incluse\nIdéal: cadeau"),
    ("epicerie", "arachides-grillees", "Arachides grillées salées 1 kg", 3000, 60, False, "arachides cacahuètes apéritif snack",
     "Arachides du bassin arachidier, grillées et légèrement salées.",
     "Poids: 1 kg\nOrigine: Kaolack\nConservation: au sec"),

    ("sport", "ballon-football-taille5", "Ballon de football taille 5", 11000, 30, False, "ballon football foot match navétanes",
     "Ballon cousu main, taille officielle 5, pour le terrain comme pour la plage.",
     "Taille: 5\nRevêtement: synthétique\nUsage: herbe, sable"),
    ("sport", "tapis-yoga-indigo", "Tapis de yoga indigo", 14500, 20, True, "tapis yoga fitness sport maison",
     "Tapis antidérapant de 6 mm, avec sangle de transport en wax.",
     "Épaisseur: 6 mm\nDimensions: 183 x 61 cm\nSangle: wax"),
    ("sport", "gourde-isotherme", "Gourde isotherme 750 ml", 8500, 35, False, "gourde bouteille eau isotherme sport",
     "Gourde en inox double paroi : 24 heures au frais, 12 heures au chaud.",
     "Contenance: 750 ml\nMatière: inox\nSans BPA"),
    ("sport", "jeu-awale", "Jeu d'awalé en bois", 12000, 14, False, "awalé jeu société bois famille cadeau",
     "Plateau d'awalé sculpté dans le bois, livré avec ses graines.",
     "Matière: bois massif\nJoueurs: 2\nÂge: dès 6 ans"),
    ("sport", "corde-a-sauter", "Corde à sauter lestée", 5500, 40, False, "corde sauter cardio fitness",
     "Corde à sauter avec poignées lestées et câble réglable.",
     "Longueur: réglable 3 m\nPoignées: lestées\nNiveau: tous"),
    ("sport", "sac-plage-wax", "Sac de plage en wax", 10500, 18, True, "sac plage été wax vacances",
     "Grand sac de plage en wax doublé, avec pochette étanche intérieure.",
     "Dimensions: 50 x 38 cm\nPochette: étanche\nAnses: renforcées"),
]

# Seconde sélection : chaque catégorie compte au moins 20 références. Chaque
# référence complémentaire possède sa propre illustration locale.
_COMPLEMENTS = {
    "mode": [
        ("jupe-wax-saly", "Jupe portefeuille wax Saly", 15500),
        ("pantalon-lin-dakar", "Pantalon droit en lin", 22000),
        ("top-bazin-ndeye", "Top bazin Ndeye", 14500),
        ("veste-wax-senegal", "Veste courte en wax", 28500),
        ("ensemble-pagne-fleuri", "Ensemble pagne fleuri", 30000),
        ("kaftan-broderie-sokhna", "Kaftan brodé Sokhna", 38000),
        ("chemise-wax-male", "Chemise wax Malé", 19500),
        ("ceinture-cuir-plateau", "Ceinture en cuir tressé", 7500),
        ("pochette-wax-teranga", "Pochette zippée Teranga", 6500),
        ("chapeau-paille-saly", "Chapeau en paille de Saly", 9000),
        ("boucles-bijoux-touba", "Boucles d'oreilles artisanales", 5500),
        ("collier-perles-dakar", "Collier de perles", 8000),
        ("bracelet-cuir-goree", "Bracelet cuir Gorée", 4500),
        ("cravate-wax-baobab", "Cravate en wax Baobab", 8500),
    ],
    "beaute": [
        ("huile-neem-pure", "Huile de neem pure 100 ml", 5500),
        ("huile-hibiscus-cheveux", "Huile d'hibiscus cheveux 100 ml", 7500),
        ("lait-corps-karite", "Lait corps au karité 250 ml", 6500),
        ("gommage-cafe-touba", "Gommage corps au café Touba", 6000),
        ("baume-levres-bissap", "Baume à lèvres au bissap", 3000),
        ("shampoing-karite-doux", "Shampoing doux au karité", 7000),
        ("apres-shampoing-baobab", "Après-shampoing au baobab", 7500),
        ("argile-verte-kaolack", "Argile verte de Kaolack", 4500),
        ("eau-fleur-oranger", "Eau florale de fleur d'oranger", 6500),
        ("encens-bois-santal", "Encens bois de santal", 5000),
        ("bougie-parfumee-dakar", "Bougie parfumée ambrée", 8500),
        ("trousse-soins-wax", "Trousse de soins en wax", 12000),
        ("gant-kessa-artisanal", "Gant exfoliant kessa artisanal", 3500),
        ("savon-miel-casamance", "Savon au miel de Casamance", 2800),
    ],
    "maison": [
        ("corbeille-osier-thies", "Corbeille en osier de Thiès", 12500),
        ("plateau-bois-senegal", "Plateau de service en bois", 18000),
        ("vase-ceramique-indigo", "Vase en céramique indigo", 13500),
        ("mug-wax-dakar", "Mug décoré wax", 4500),
        ("assiette-calebasse", "Assiette en calebasse", 6500),
        ("set-table-bogolan", "Set de table bogolan x4", 9000),
        ("rideau-wax-salon", "Rideau en wax pour salon", 24000),
        ("housse-coussin-wax", "Housse de coussin wax", 7000),
        ("bougie-calebasse", "Bougie décorative calebasse", 9500),
        ("miroir-osier-rond", "Miroir rond en fibres naturelles", 22000),
        ("tabouret-bois-senegal", "Tabouret bas en bois", 26500),
        ("corbeille-linge-tressee", "Corbeille à linge tressée", 17500),
        ("set-cuillere-bois", "Set de cuillères en bois", 8000),
        ("napperon-bogolan-x4", "Napperons bogolan x4", 7500),
    ],
    "electronique": [
        ("smartphone-teranga-s2", "Smartphone Teranga S2", 109000),
        ("telephone-simple-dakar", "Téléphone simple", 18000),
        ("casque-bluetooth-baobab", "Casque Bluetooth Baobab", 22000),
        ("micro-cravate-usb", "Micro-cravate USB-C", 12000),
        ("support-telephone-bois", "Support téléphone en bois", 6500),
        ("cable-usbc-renforce", "Câble USB-C renforcé 2 m", 4500),
        ("adaptateur-multiplug", "Adaptateur secteur multiprise", 8500),
        ("veilleuse-led-usb", "Veilleuse LED USB", 5500),
        ("lampe-frontale-rechargeable", "Lampe frontale rechargeable", 9500),
        ("ventilateur-usb", "Mini ventilateur USB", 7000),
        ("hub-usb-4-ports", "Hub USB 4 ports", 8000),
        ("carte-memoire-128go", "Carte mémoire 128 Go", 11500),
        ("souris-sans-fil", "Souris sans fil ergonomique", 9000),
        ("clavier-sans-fil", "Clavier sans fil compact", 14500),
    ],
    "epicerie": [
        ("the-vert-senegal-250", "Thé vert 250 g", 2500),
        ("cafe-touba-arabica", "Café Touba Arabica 250 g", 2200),
        ("miel-baobab-250", "Miel de baobab 250 g", 4500),
        ("sirop-bissap-500", "Sirop de bissap 500 ml", 3500),
        ("poudre-bouye-500", "Poudre de bouye 500 g", 4000),
        ("fonio-precuit-500", "Fonio précuit 500 g", 3000),
        ("mil-local-1kg", "Mil local en grains 1 kg", 2500),
        ("riz-brise-senegal-1kg", "Riz brisé 1 kg", 1200),
        ("huile-arachide-1l", "Huile d'arachide artisanale 1 l", 3500),
        ("piment-sec-thies", "Piment sec de Thiès", 1800),
        ("epices-yassa", "Mélange d'épices yassa", 2500),
        ("epices-mafe", "Mélange d'épices mafé", 2500),
        ("confiture-mangue", "Confiture de mangue 350 g", 3200),
        ("noix-cajou-grillees", "Noix de cajou grillées 250 g", 4500),
    ],
    "sport": [
        ("ballon-basket-dakar", "Ballon de basket", 13500),
        ("ballon-volley-plage", "Ballon de volley plage", 12500),
        ("raquette-badminton-x2", "Raquettes de badminton x2", 15000),
        ("frisbee-wax", "Frisbee coloré wax", 4500),
        ("elastique-fitness", "Élastique de fitness", 6500),
        ("haltères-2kg", "Haltères 2 kg la paire", 12000),
        ("rouleau-massage", "Rouleau de massage", 9000),
        ("sac-sport-indigo", "Sac de sport indigo", 18500),
        ("casquette-running", "Casquette running légère", 6500),
        ("chaussettes-sport-x3", "Chaussettes sport x3", 5500),
        ("serviette-sport-microfibre", "Serviette sport microfibre", 6000),
        ("genouillere-sport", "Genouillère de maintien", 7500),
        ("pompe-ballon-compacte", "Pompe à ballon compacte", 3500),
        ("poche-hydratation-running", "Poche d'hydratation running", 16500),
    ],
}

for _categorie, _produits in _COMPLEMENTS.items():
    for _index, (_slug, _nom, _prix) in enumerate(_produits):
        _mots = f"{_nom.lower()} {_categorie} cadeau qualité artisanat"
        _description = f"{_nom}, sélectionné avec soin pour accompagner votre quotidien."
        _caracteristiques = f"Catégorie: {dict((c[0], c[1]) for c in CATEGORIES)[_categorie]}\n"
        _caracteristiques += "Origine: sélection Teranga Market\nDisponibilité: stock limité"
        PRODUITS.append((_categorie, _slug, _nom, _prix, 8 + (_index * 3) % 35, _index < 3,
                         _mots, _description, _caracteristiques))

CODES_PROMO = [
    ("BIENVENUE10", 10, 0, 0),        # 10 % sans minimum
    ("TERANGA5000", 0, 5000, 50000),  # 5 000 F dès 50 000 F d'achat
]


# Anciens libellés remplacés dans les bases existantes (le site ne mentionne plus de lieu précis).
# Le nom d'un produit ne se modifie pas dans le back-office : ce fichier en reste la référence.
ANCIENS_NOMS = {
    'Pantalon droit en lin': 'Pantalon droit en lin Dakar',
    'Veste courte en wax': 'Veste courte en wax Sénégal',
    'Ceinture en cuir tressé': 'Ceinture en cuir Plateau',
    'Collier de perles': 'Collier de perles Dakar',
    'Bougie parfumée ambrée': 'Bougie parfumée Dakar',
    'Mug décoré wax': 'Mug décoré wax Dakar',
    'Téléphone simple': 'Téléphone simple Dakar',
    'Thé vert 250 g': 'Thé vert du Sénégal 250 g',
    'Riz brisé 1 kg': 'Riz brisé du Sénégal 1 kg',
    'Ballon de basket': 'Ballon de basket Dakar',
    "Boucles d'oreilles artisanales": "Boucles d'oreilles Touba",
}
# Morceaux de description remplacés seulement s'ils sont encore présents : une description réécrite
# depuis le back-office est conservée telle quelle.
ANCIENNES_DESCRIPTIONS = (
    ("Taillée et cousue à Dakar.", "Taillée et cousue main."),
    ("accompagner votre quotidien à Dakar.", "accompagner votre quotidien."),
    ("moulu finement, à la sénégalaise.", "moulu finement, selon la recette traditionnelle."),
)


def _actualiser_libelles(p: Produit, nom: str) -> None:
    ancien_nom = ANCIENS_NOMS.get(nom)
    if ancien_nom and p.nom == ancien_nom:
        p.nom = nom
    if ancien_nom and (p.description or "").startswith(ancien_nom + ","):
        p.description = nom + p.description[len(ancien_nom):]
    for ancien, nouveau in ANCIENNES_DESCRIPTIONS:
        if ancien in (p.description or ""):
            p.description = p.description.replace(ancien, nouveau)


def charger_catalogue(forcer: bool = False) -> None:
    """Ajoute les produits et codes promo manquants.

    Les éléments existants ne sont pas modifiés (sauf les mots-clés de recherche) : prix, stocks, descriptions, mises hors ligne
    et codes désactivés depuis le back-office survivent aux redémarrages. `forcer=True`
    (python -m app.catalogue) réaligne tout sur ce fichier.
    """
    creer_tables()
    with SessionLocal() as s:
        cats = {}
        for slug, nom, accroche, couleur in CATEGORIES:
            c = s.scalar(select(Categorie).where(Categorie.slug == slug)) or Categorie(slug=slug)
            c.nom, c.accroche, c.couleur = nom, accroche, couleur
            s.add(c)
            cats[slug] = c
        s.flush()
        for (cat, slug, nom, prix, stock, nouveau, mots, desc, carac) in PRODUITS:
            p = s.scalar(select(Produit).where(Produit.slug == slug))
            if p and not forcer:
                # Les mots-clés ne se modifient pas dans le back-office : ce fichier en reste la référence.
                p.mots_cles = mots
                _actualiser_libelles(p, nom)
                continue
            p = p or Produit(slug=slug)
            p.nom, p.prix, p.stock, p.nouveaute, p.en_ligne = nom, prix, stock, nouveau, True
            p.mots_cles, p.description, p.caracteristiques = mots, desc, carac
            p.image = ""   # la photo est retrouvée par son nom de fichier (services.image_produit)
            p.categorie = cats[cat]
            s.add(p)
        for code, pct, montant, minimum in CODES_PROMO:
            cp = s.scalar(select(CodePromo).where(CodePromo.code == code))
            if cp and not forcer:
                continue
            cp = cp or CodePromo(code=code)
            cp.pourcentage, cp.montant, cp.minimum, cp.actif = pct, montant, minimum, True
            s.add(cp)
        s.commit()


if __name__ == "__main__":
    charger_catalogue(forcer=True)
    print("Catalogue chargé.")
