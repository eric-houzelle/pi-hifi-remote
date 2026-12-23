"""Statistiques d'écoute : le temps écouté par période, et ce qui a le plus été écouté.

PlayStats lit la base de plays.py. Les jours et les mois sont ceux du Pi : leurs limites sont
calculées à l'heure locale, puis comparées aux débuts d'écoute, gardés en UTC. Une écoute
compte ainsi tout entière au jour où elle commence.
"""
import time
from datetime import date, datetime, timedelta, timezone

PERIODS = ("week", "month", "year", "all")
TOP = 10  # morceaux, artistes et albums au plus par classement

# En dixièmes de seconde, la précision de la base : des sommes de flottants départageraient
# au hasard des temps égaux.
TENTHS = "CAST(ROUND(listened * 10) AS INTEGER)"
# Sans identifiant Deezer (« 0 » pour un MP3 personnel), le nom en tient lieu ; « ~ » évite de
# le prendre pour un identifiant.
ARTIST = "CASE WHEN artist_id IN ('', '0') THEN '~' || artist ELSE artist_id END"
ALBUM = "CASE WHEN album_id IN ('', '0') THEN '~' || album ELSE album_id END"


def _next_month(day):
    return date(day.year + day.month // 12, day.month % 12 + 1, 1)


def _utc(day):
    """Le début de ce jour à l'heure du Pi, écrit comme `started_at`."""
    start = datetime(day.year, day.month, day.day).astimezone(timezone.utc)
    return start.strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_day(started_at):
    start = datetime.strptime(started_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return start.astimezone().date()


class PlayStats:
    def __init__(self, store, wall=time.time):
        self.store = store
        self.wall = wall

    def read(self, period):
        if period not in PERIODS:
            raise ValueError(f"période inconnue : {period}")
        today = datetime.fromtimestamp(self.wall()).date()
        by_day = period in ("week", "month")
        with self.store.open() as db:
            db.execute("BEGIN")  # toutes les lectures voient la même base, même si une écoute s'y ajoute
            days = self._limits(db, period, today)
            limits = [_utc(day) for day in days]
            tenths = [db.execute(f"SELECT COALESCE(SUM({TENTHS}), 0) FROM plays"
                                 " WHERE started_at >= ? AND started_at < ?", between).fetchone()[0]
                      for between in zip(limits, limits[1:])]
            # Une ligne par morceau suffit à tout classer. Le « + » écarte l'index, plus lent
            # qu'une lecture de toute la table quand la période en prend une grande part.
            groups = db.execute(f"SELECT track_id, {ARTIST}, {ALBUM}, SUM({TENTHS}), COUNT(*), MAX(id)"
                                " FROM plays WHERE +started_at >= ? AND +started_at < ? GROUP BY 1, 2, 3",
                                (limits[0], limits[-1])).fetchall()
            tracks = self._top(db, groups, 0, ("track_id", "title", "artist", "album_id", "cover"))
            artists = self._top(db, groups, 1, ("artist_id", "artist", "cover"))
            albums = self._top(db, groups, 2, ("album_id", "album", "artist", "cover"))
        name = (lambda day: day.isoformat()) if by_day else (lambda day: day.isoformat()[:7])
        return {
            "period": period,
            "unit": "day" if by_day else "month",
            "current": name(today),
            "listened": sum(tenths) / 10,
            "count": sum(group[4] for group in groups),
            "buckets": [{"date": name(day), "listened": t / 10} for day, t in zip(days, tenths)],
            "tracks": [dict(zip(("id", "title", "artist", "album_id", "cover", "listened", "count"), x))
                       for x in tracks],
            "artists": [dict(zip(("id", "name", "cover", "listened", "count"), x)) for x in artists],
            "albums": [dict(zip(("id", "title", "artist", "cover", "listened", "count"), x)) for x in albums],
        }

    @staticmethod
    def _limits(db, period, today):
        """Le premier jour de chaque barre du graphique, puis celui qui suit la période."""
        if period == "week":
            monday = today - timedelta(days=today.weekday())
            return [monday + timedelta(days=i) for i in range(8)]
        if period == "month":
            day, end = today.replace(day=1), _next_month(today)
            return [day + timedelta(days=i) for i in range((end - day).days + 1)]
        if period == "year":
            return [date(today.year, month, 1) for month in range(1, 13)] + [date(today.year + 1, 1, 1)]
        # Tout : jusqu'à la dernière écoute, que l'horloge du Pi a pu dater après aujourd'hui.
        first, last = db.execute("SELECT (SELECT MIN(started_at) FROM plays),"
                                 " (SELECT MAX(started_at) FROM plays)").fetchone()
        days = [today, _local_day(first), _local_day(last)] if first else [today]
        months = [min(days).replace(day=1)]
        while months[-1] <= max(days):
            months.append(_next_month(months[-1]))
        return months

    @staticmethod
    def _top(db, groups, key, columns):
        """Les premiers par temps, puis par nombre d'écoutes, puis le dernier écouté.

        Noms et pochette sont ceux de l'écoute la plus récente.
        """
        totals = {}
        for group in groups:
            if group[key] == "~":
                continue  # ni identifiant ni nom : rien à montrer
            _, _, _, tenths, count, last = group
            t = totals.get(group[key])
            if t is None:
                totals[group[key]] = [tenths, count, last]
            else:
                t[0] += tenths
                t[1] += count
                t[2] = max(t[2], last)
        return [(*db.execute(f"SELECT {', '.join(columns)} FROM plays WHERE id = ?", (last,)).fetchone(),
                 tenths / 10, count)
                for tenths, count, last in sorted(totals.values(), reverse=True)[:TOP]]
