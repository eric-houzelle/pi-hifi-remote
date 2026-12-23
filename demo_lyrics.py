"""Paroles de démonstration, inventées comme les morceaux de demo_player.py ; sans réseau.

Un cas de chaque sorte ; les titres absents d'ici n'ont pas de paroles.
"""
import lrc

_SYNCED = {
    "Encre bleue": """
[00:06.00]J'ai renversé la nuit sur un cahier
[00:12.50]Les lignes ont pris l'eau sans se noyer
[00:19.00]
[00:24.00][01:12.00][02:04.00]Encre bleue, encre bleue
[00:29.50][01:17.50][02:09.50]Tu sèches quand il pleut
[00:35.00][01:23.00][02:15.00]
[00:48.00]J'ai plié la marge en petit bateau
[00:54.50]Il connaît déjà le chemin de l'eau
[01:01.00]Un mot s'est assis tout au bout du quai
[01:07.00]Il attend la phrase qui le suivait
[01:36.00]Ce soir le buvard a des airs de mer
[01:42.50]Et mon encrier regarde à travers
[01:50.00]Je tourne la page, elle tourne aussi
[01:57.00]On ne sait plus bien laquelle on écrit
[02:36.00]Encre bleue
""",
    "À contre-jour": """
[offset:+500]
[00:10.50]Tu passes la porte avant ton ombre
[00:17.50]Elle hésite un peu sur le carrelage
[00:25.00]Je compte à l'envers jusqu'à la pénombre
[00:32.50]Le soleil range son bagage
[00:41.00][01:40.50][02:52.50]À contre-jour, à contre-jour
[00:48.00][01:47.50][02:59.50]Les fenêtres font demi-tour
[00:56.00][01:56.00][03:08.00]
[01:12.50]La poussière danse et ne pèse rien
[01:20.00]Un fauteuil bâille au milieu du salon
[01:28.50]Le chat dessine un trait de fusain
[02:24.50]Reste encore un peu dans l'encadrement
[02:33.00]Le soir te découpe tout doucement
""",
    "La Digue": """
[00:08.00]La digue a mis son manteau de sel
[00:15.50]Les mouettes lui parlent à tue-tête
[00:23.00]Elle répond d'un haussement d'ailes
[00:30.50]Et garde un caillou pour chaque tempête
[00:40.00][01:30.00][02:40.00]Tiens bon, la digue, tiens
[00:46.00][01:36.00][02:46.00]La mer revient demain
[00:53.00][01:43.00][02:53.00]
[01:05.00]Un seau rouge oublié monte la garde
[01:13.00]Trois crabes tiennent conseil dessous
[01:21.00]Le phare cligne et puis les regarde
[02:10.00]Quand la marée aura tout relu
[02:18.00]Il restera nos pas dessus
""",
}

_PLAIN = {
    "Sel et Sémaphore": """
Un sémaphore apprend à saluer
Il lève un bras, puis l'autre, et recommence
Les cargos passent sans le remarquer
Le vent lui sert de correspondance

Sel et sémaphore
On se fait signe encore
Sel et sémaphore
D'un bord à l'autre bord

La brume a mangé la moitié des mots
Il manque un verbe au milieu de la baie
Je le remplace par un bruit d'eau
Et tu réponds comme si tu savais
""",
}

_INSTRUMENTAL = ("Trois bougies", "Neige à l'écluse")

TITLES = (*_SYNCED, *_PLAIN, *_INSTRUMENTAL)


class DemoLyrics:
    """Répond comme LyricsFinder (lyrics.py)."""

    def find(self, track):
        title = track["title"]
        if title in _SYNCED:
            return {"kind": "synced", "lines": lrc.parse(_SYNCED[title]), "source": "demo"}
        if title in _PLAIN:
            return {"kind": "plain", "source": "demo",
                    "lines": [{"at": None, "text": line} for line in _PLAIN[title].strip().splitlines()]}
        if title in _INSTRUMENTAL:
            return {"kind": "instrumental", "lines": [], "source": "demo"}
        return {"kind": "none", "lines": [], "source": None}
