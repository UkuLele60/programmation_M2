from qgis.core import (
    QgsProject,
    QgsRectangle,
    QgsCoordinateReferenceSystem,
    QgsLayoutItemMap,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsUnitTypes,
    QgsLayoutExporter,
    QgsVectorLayer,
    QgsFeatureRequest,
    QgsLayoutItemLegend,
    QgsCategorizedSymbolRenderer,
    QgsRuleBasedRenderer,
    QgsFillSymbol,
    QgsRendererCategory,
    QgsRasterLayer,
    QgsPointPatternFillSymbolLayer,
    QgsMarkerSymbol,
    QgsLayoutItemPicture,
)

from pathlib import Path
from shapely.geometry import box
import pandas as pd
import geopandas as gpd
import requests
import os
import json

# ==== ENTREES ET CONSTANTES ====

# Tuple contenant les cordonnées latitude / longitude des points du rectangle
# à utiliser pour filtrer les recherches dans une zone géographique plus restreinte
# (coordonées top-left, puis bottom-right)

BBOX = (-2.0, 42.2, 3.4, 43.8)

# Dossier qui va contenir les données téléchargées au cours du script
# (le dossier sera créé s'il n'existe pas encore)

DATA_FOLDER_PATH = r"C:\Users\grill\OneDrive\Documents\Master\M2\Programmation\projet\data\out\download"
os.makedirs(DATA_FOLDER_PATH, exist_ok=True)

# Dossier qui contient les fichiers de données communes
# Informations communes insee (2025) : https://www.data.gouv.fr/api/1/datasets/r/f5df602b-3800-44d7-b2df-fa40a0350325

INFO_INSEE_CSV_PATH = r"C:\Users\grill\OneDrive\Documents\Master\M2\Programmation\projet\data\communes_france_2025.csv"

# Shapefile contenant les polygones des communes de France : https://www.data.gouv.fr/api/1/datasets/r/0e117c06-248f-45e5-8945-0e79d9136165

SHAPE_COMMUNES_PATH = r"C:\Users\grill\OneDrive\Documents\Master\M2\Programmation\projet\data\communes-20220101-shp"

# Là où seront stockées les cartes générées
# (le dossier sera créé s'il n'existe pas encore)

OUTPUT_FOLDER_PATH = r"C:\Users\grill\OneDrive\Documents\Master\M2\Programmation\projet\data\out\cartes_generees"
os.makedirs(OUTPUT_FOLDER_PATH, exist_ok=True)

# ==== Récupération des données en fonction de la bbox choisie ====


def fetch_burnt_areas_information():
    # Va créer un fichier geojson contenant les informations des zones brûlées
    # en France contenues dans la bbox d'entrée
    # Utilisation de l'API "https://maps.effis.emergency.copernicus.eu"

    # L'API n'utilise pas un tuple en paramètre, mais simplement les coordonnées séparées par des virgules
    print(
        "Récupération des zones ayant brulé via l'API 'https://maps.effis.emergency.copernicus.eu'"
    )
    bbox_parameter = ",".join(str(b) for b in BBOX)

    # Des fois, l'API n'arrive pas à répondre et une erreur survient, nous allons essayer plusieurs fois de l'appeler
    nb_tries = 3
    current_try_index = 1
    while True:
        try:
            response = requests.get(
                "https://maps.effis.emergency.copernicus.eu/effis",
                params={
                    "service": "WFS",
                    "request": "getfeature",
                    "typename": "ms:modis.ba.poly",
                    "version": "1.1.0",
                    "outputformat": "GEOJSON",
                    "bbox": bbox_parameter,
                },
            )
            output_filename = os.path.join(DATA_FOLDER_PATH, "burnt_areas.geojson")

            with open(output_filename, "wb") as file:
                file.write(response.content)

            return output_filename
        except:
            current_try_index += 1
            if current_try_index > nb_tries:
                raise RuntimeError(
                    f"Erreur lors de l'appel API plus après {nb_tries} tentatives, abandon"
                )


def fetch_ign_api_nature_information():
    # Recherche des zones protégées recensées par l'IGN et accessibles via l'API https://apicarto.ign.fr/api/nature
    # Va générer un fichier geojson pour chacune des types de zones protégées choisies
    print(
        "Récupération des zones protégées sur l'API https://apicarto.ign.fr/api/nature"
    )

    # Il y a beaucoup d'APIs différentes, nous allons choisir les plus intéressantes pour notre cas d'usage
    sub_apis = [
        "znieff1",
        "pn",
    ]

    # Nous allons garder le chemin vers le fichier geojson pour chaque api intérrogée
    result = {}

    # Il faut définir un polygone au format geojson pour interroger l'API correctement
    x1, y1, x2, y2 = BBOX
    filter_geometry = {
        "type": "Polygon",
        "coordinates": [[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]],
    }

    for sub_api in sub_apis:
        print(f" -> Recherche des zones protégées de type {sub_api}")
        output_path = os.path.join(DATA_FOLDER_PATH, f"ign_nature-{sub_api}.geojson")
        response = requests.post(
            f"https://apicarto.ign.fr/api/nature/{sub_api}",
            json={"geom": filter_geometry},
        )
        with open(output_path, "w") as file:
            json.dump(response.json(), file)
        result[sub_api] = output_path

    return result


def load_join_insee_geopandas():
    # Récupère les informations d'un fichier csv (information insee des communes)
    # et shapefile (délimitations des communes) pour créer un fichier geojson contenant les informations jointes

    print("Chargement des informations communes dans la zone")

    insee_df = pd.read_csv(INFO_INSEE_CSV_PATH, dtype={"code_insee": str}, index_col=0)

    shape_df = gpd.read_file(SHAPE_COMMUNES_PATH)
    shape_df["insee"] = shape_df["insee"].astype(str)

    # On veut récupérer les villes qui sont (entièrement ou partiellement) dans la bbox d'entrée
    communes_intersect = shape_df[shape_df.intersects(box(*BBOX))][["insee", "geometry"]].copy()

    join_df = communes_intersect.merge(
        insee_df, left_on="insee", right_on="code_insee", how="left"
    )

    output_path = os.path.join(DATA_FOLDER_PATH, "insee_infos.geojson")
    join_df.to_file(output_path, driver="GeoJSON")

    return output_path

# On va créer un geopandas de référence pour calculer l'intersection entre les communes et les zones brûlées
# (beaucoup plus rapide que d'utiliser qgis !)
def compute_pct_burnt_intersection(insee_path, burnt_areas_path):
    burnt_areas_df = gpd.read_file(burnt_areas_path)
    insee_df = gpd.read_file(insee_path)

    # Reprojection en CRS métrique pour que les calculs soient cohérents
    insee_proj = insee_df.to_crs("EPSG:2154")
    burnt_proj = burnt_areas_df.to_crs("EPSG:2154")

    burnt_geom = burnt_proj[["geometry"]]
    burnt_union = burnt_geom.dissolve()

    insee_for_overlay = insee_proj[["insee", "geometry"]]
    inter = gpd.overlay(insee_for_overlay, burnt_union, how="intersection")
    insee_proj["area_insee"] = insee_proj.geometry.area

    inter["area_inter"] = inter.geometry.area

    inter_agg = inter.groupby("insee")["area_inter"].sum()

    insee_proj["pct_burnt"] = (
        insee_proj["insee"].map(inter_agg) / insee_proj["area_insee"] * 100
    ).fillna(0)
    
    # Pas besoin des communes avec un pourcentage de brulure nul
    insee_proj = insee_proj[insee_proj["pct_burnt"] > 0]
    
    return insee_proj.copy()

# On initialise le projet QGIS

project = QgsProject.instance()
manager = project.layoutManager()

# Avant de commencer, on va repartir d'un projet complètement blanc
project.clear()

burnt_areas_geojson_path = fetch_burnt_areas_information()

geojson_path_by_ign_api = fetch_ign_api_nature_information()
znieff1_geojson_path = geojson_path_by_ign_api["znieff1"]
pn_geojson_path = geojson_path_by_ign_api["pn"]

insee_info_path = load_join_insee_geopandas()
insee_with_burnt_info_df = compute_pct_burnt_intersection(insee_info_path, burnt_areas_geojson_path)


# ==== Import des données sur la carte ====

urlWithParams = "type=xyz&url=http://tile.openstreetmap.org/{z}/{x}/{y}.png"
osm = QgsRasterLayer(urlWithParams, "OpenStreetMap", "wms")

print("Chargement des couches de données")
communes = QgsVectorLayer(insee_info_path, "communes", "ogr")
burnt_areas = QgsVectorLayer(burnt_areas_geojson_path, "Surfaces brûlées", "ogr")
znieff1 = QgsVectorLayer(znieff1_geojson_path, "ZNIEFF", "ogr")
pn = QgsVectorLayer(pn_geojson_path, "Parc National", "ogr")

print("Ajout des couches à la carte")
project.addMapLayer(osm)
osm.setOpacity(0.75)
project.addMapLayer(pn)
project.addMapLayer(znieff1)
project.addMapLayer(burnt_areas)
project.addMapLayer(communes)

crs = QgsCoordinateReferenceSystem.fromEpsgId(4326)
project.setCrs(crs)
project.setEllipsoid("EPSG:2154")

# Symbologie de toutes les couches (excepté "communes" qui sera fait dynamiquement)
print("Mise à jour de la symbologie")

# Surfaces brûlées : rouge (bordure + remplissage)
burnt_symbol = QgsFillSymbol.createSimple({
    "color": "255,0,0,255",          
    "outline_color": "255,0,0,255", 
    "outline_width": "0.4",
    "line_style": "solid",
})
burnt_areas.renderer().setSymbol(burnt_symbol)
burnt_areas.triggerRepaint()
iface.layerTreeView().refreshLayerSymbology(burnt_areas.id())

# pour les ZNIEFF : contour vert puis remplissage en petits points verts

znieff_base_symbol = QgsFillSymbol.createSimple({
    "color": "0,0,0,0",             
    "outline_color": "0,150,0,255", 
    "outline_width": "0.4",
    "line_style": "solid",
})

# On ajoute des petits cercles verts
marker_symbol = QgsMarkerSymbol.createSimple({
    "name": "circle",
    "color": "0,150,0,255",          
    "size": "0.8",
    "outline_color": "0,150,0,255",   
    "outline_width": "0",             
})


point_pattern = QgsPointPatternFillSymbolLayer()
point_pattern.setSubSymbol(marker_symbol)
point_pattern.setDistanceX(2)  
point_pattern.setDistanceY(2)  

# On ajoute ce remplissage au symbole de base
znieff_base_symbol.appendSymbolLayer(point_pattern)

znieff1.renderer().setSymbol(znieff_base_symbol)
znieff1.triggerRepaint()
iface.layerTreeView().refreshLayerSymbology(znieff1.id())

# Parcs nationaux : vert foncé, bordure + remplissage
pn_symbol = QgsFillSymbol.createSimple({
    "color": "0,100,0,80",          
    "outline_color": "0,100,0,255", 
    "outline_width": "0.4",
    "line_style": "solid",
})
pn.renderer().setSymbol(pn_symbol)
pn.triggerRepaint()
iface.layerTreeView().refreshLayerSymbology(pn.id())

# Rafraîchir l’affichage
iface.mapCanvas().refresh()

# Fonction pour supprimer un layout existant déjà (évitant certains bugs)

def try_delete_layout(layout_name, manager):
    for layout in manager.printLayouts():
        if layout.name() == layout_name:
            manager.removeLayout(layout)

# BOUCLE

print("Début de la génération des cartes (une carte pour chaque commune où au moins une zone brulée a été présente)")
print(f"{len(insee_with_burnt_info_df)} cartes à générer")

for idx, (_, row) in enumerate(insee_with_burnt_info_df.iterrows()):
    if idx > 20:
        break
    nom_commune = row["nom_standard"]
    code_insee = row["insee"]
    print(f"Génération de carte pour la commune {nom_commune} (avec insee {code_insee})")
    # Entre 0 et 100
    pct_burnt_area = row["pct_burnt"]
    

    # Créer le layout à utiliser pour la ville, en vérifiant qu'il n'existe pas déjà
    nom_layout = f"{code_insee}_{nom_commune}"

    try_delete_layout(nom_layout, manager)

    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(nom_layout)

    manager.addLayout(layout)

    # Charger une carte vide
    map = QgsLayoutItemMap(layout)
    map.setRect(20, 20, 20, 20)

    expression = f"insee = {code_insee}"

    # Zoom vers l'endroit qui nous intéresse
    communes.selectByExpression(expression)
    iface.mapCanvas().zoomToSelected(communes)
    iface.mapCanvas().zoomByFactor(1.3)

    # Mettre un canvas basique
    
    layout.addLayoutItem(map)

    # Mettre finalement le canvas courant
    canvas = iface.mapCanvas()
    map.setExtent(canvas.extent())

    layout.addLayoutItem(map)

    # Redimensionner la carte
    map.attemptMove(QgsLayoutPoint(5, 27, QgsUnitTypes.LayoutMillimeters))
    map.attemptResize(QgsLayoutSize(220, 178, QgsUnitTypes.LayoutMillimeters))
    map.setFrameEnabled(True)

    # Symbologie dynamique : colorier le contour de la commune en cours
    
    symbol = QgsFillSymbol.createSimple(
        {
            "line_style": "solid",
            "line_width": "0.2",
            "color": "0,0,0,0",
            "outline_color": "0,0,0,0",
        }
    )
    symbol_selected = QgsFillSymbol.createSimple(
        {
            "line_style": "solid",
            "line_width": "0.655",
            "color": "255,0,0,0",
            "outline_color": "0,0,0,255",
        }
    )

    color_layer = QgsRendererCategory(None, symbol, "caché", True)
    color_layer_selected = QgsRendererCategory(code_insee, symbol_selected, "Commune", True)

    renderer = QgsCategorizedSymbolRenderer("insee", [color_layer, color_layer_selected])

    communes.setRenderer(renderer)
    communes.triggerRepaint()

    iface.mapCanvas().refresh()

    # Légende personnalisée
    
    tree_layers = project.layerTreeRoot().children()
    checked_layers = [layer.name() for layer in tree_layers if layer.isVisible()]

    legend = QgsLayoutItemLegend(layout)
    
    # legend.setTitle("")
    
    layout.addLayoutItem(legend)
    
    legend.attemptMove(QgsLayoutPoint(240, 24, QgsUnitTypes.LayoutMillimeters))
    
    # Lier la légende à l’item carte
    legend.setLinkedMap(map)

    # N’afficher que les couches qui ont des objets visibles dans l’emprise de la carte
    
    legend.setLegendFilterByMapEnabled(True)
    
    # Retirer définitivement des couches de la légende
    
    legend.setAutoUpdateModel(False)
    
    m = legend.model()
    g = m.rootGroup()
    layers_to_remove = [
        layer for layer in project.mapLayers().values()
        if layer.name() in ["communes", "OpenStreetMap"]
    ]
    for l in layers_to_remove:
        g.removeLayer(l)
    
    legend.adjustBoxSize()

    # Titre
    title = QgsLayoutItemLabel(layout)
    
    # On utilise la colonne "nom_a" pour avoir un résultat vraiment pro
    title.setText(f"Le risque incendie {row['nom_a']}")
    title.setFont(QFont("Verdana", 28))
    title.adjustSizeToText()

    layout.addLayoutItem(title)

    title.attemptMove(QgsLayoutPoint(5, 4, QgsUnitTypes.LayoutMillimeters))
    title.attemptResize(QgsLayoutSize(250, 25, QgsUnitTypes.LayoutMillimeters))


    # Échelle
    scalebar = QgsLayoutItemScaleBar(layout)
    scalebar.setStyle("Single Box")
    scalebar.setUnits(QgsUnitTypes.DistanceKilometers)
    scalebar.setNumberOfSegments(2)
    scalebar.setNumberOfSegmentsLeft(0)
    scalebar.setUnitsPerSegment(1)
    scalebar.setLinkedMap(map)
    scalebar.setUnitLabel("km")
    scalebar.setFont(QFont("Verdana", 20))
    scalebar.update()

    layout.addLayoutItem(scalebar)

    scalebar.attemptMove(QgsLayoutPoint(10, 185, QgsUnitTypes.LayoutMillimeters))
    
    # Texte
    TextCustom = QgsLayoutItemLabel(layout)
    
    pct_burnt = row['pct_burnt']
    densite = row['densite']
    
    if densite > 200 and pct_burnt < 3:
        risque = "moyen"
    elif densite < 50 and pct_burnt < 3:
        risque = "faible"
    elif 50 <= densite <= 200 and pct_burnt < 3:
        risque = "faible"
    elif densite > 200 and 3 <= pct_burnt <= 15:
        risque = "élevé"
    elif densite < 50 and 3 <= pct_burnt <= 15:
        risque = "moyen"
    elif 50 <= densite <= 200 and 3 <= pct_burnt <= 15:
        risque = "moyen"
    elif densite > 200 and pct_burnt > 15:
        risque = "élevé"
    elif densite < 50 and pct_burnt > 15:
        risque = "moyen"
    elif 50 <= densite <= 200 and pct_burnt > 15:
        risque = "moyen"
    else:
        risque = "non déterminé"
    
    
    TextCustom.setText(f"""

La commune {row['nom_de']} a {int(row['population'])} habitants.
Sa densité est de {row['densite']} hab/km².

Entre 2016 et 2025, {row['pct_burnt']:.2f} % de la surface de la commune a été brûlée.

En se basant sur la densité d'habitants au km² et la surface brûlée, on peut estimer que le niveau de risque est {risque}.
    """)
    TextCustom.setFont(QFont("Verdana", 11))

    layout.addLayoutItem(TextCustom)

    TextCustom.attemptResize(QgsLayoutSize(60, 120, QgsUnitTypes.LayoutMillimeters))
    TextCustom.attemptMove(QgsLayoutPoint(230, 80, QgsUnitTypes.LayoutMillimeters))
    
    # Ajout des sources en bas de la carte

    sources_label = QgsLayoutItemLabel(layout)
    sources_label.setText("Sources : INSEE, 2021 - Copernicus, 2025 - IGN, 2025")
    sources_label.setFont(QFont("Verdana", 7))
    sources_label.adjustSizeToText()
    
    layout.addLayoutItem(sources_label)
    
    sources_label.attemptMove(QgsLayoutPoint(177.188, 205.753, QgsUnitTypes.LayoutMillimeters))

    #export
    
    manager = QgsProject.instance().layoutManager()
    layout = manager.layoutByName(nom_layout)
    exporter = QgsLayoutExporter(layout)
    exporter.exportToPdf(
        os.path.join(OUTPUT_FOLDER_PATH, f"{nom_layout}.pdf"),
        QgsLayoutExporter.PdfExportSettings(),
    )

    # On a plus besoin du layout ici, on peut le supprimer
    try_delete_layout(nom_layout, manager)
