import glob
import os

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "csv")
SONGS_CSV = os.path.join(CSV_DIR, "songs.csv")
MERGED_CSV = os.path.join(CSV_DIR, "merged.csv")


def normalize(series):
    return (
        series.str.normalize("NFKD")
        .str.encode("ascii", errors="ignore")
        .str.decode("ascii")
        .str.strip()
        .str.lower()
    )


def load_songs():
    print(f"Lade {SONGS_CSV} ...")
    df = pd.read_csv(SONGS_CSV, low_memory=False)
    df["_artist_key"] = normalize(df["artist_name"])
    df["_title_key"] = normalize(df["title"])
    print(f"  {len(df)} Zeilen aus songs.csv")
    return df


def load_artist_csvs():
    artist_files = [
        f
        for f in glob.glob(os.path.join(CSV_DIR, "*.csv"))
        if os.path.basename(f) not in ("songs.csv", "merged.csv")
    ]

    frames = []
    for path in sorted(artist_files):
        df = pd.read_csv(path)
        df = df.loc[:, ~df.columns.str.startswith("Unnamed:")]
        df["source_file"] = os.path.splitext(os.path.basename(path))[0]
        df["_artist_key"] = normalize(df["Artist"])
        df["_title_key"] = normalize(df["Title"])
        frames.append(df)
        print(f"  {os.path.basename(path)}: {len(df)} Zeilen")

    combined = pd.concat(frames, ignore_index=True, sort=False)
    print(f"  Gesamt: {len(combined)} Zeilen aus {len(artist_files)} Kuenstler-CSVs")
    return combined


def main():
    if os.path.exists(MERGED_CSV):
        os.remove(MERGED_CSV)
        print(f"Alte Datei geloescht: {MERGED_CSV}")

    songs_df = load_songs()
    lyrics_df = load_artist_csvs()

    print("Fuehre Full Outer Join aus: songs.csv[artist_name, title] <-> Kuenstler-CSVs[Artist, Title] ...")
    merged = pd.merge(
        songs_df, lyrics_df, how="outer", on=["_artist_key", "_title_key"], suffixes=("_songs", "_lyrics")
    )
    merged = merged.drop(columns=["_artist_key", "_title_key"])

    print(f"Ergebnis: {len(merged)} Zeilen, {len(merged.columns)} Spalten")
    merged.to_csv(MERGED_CSV, index=False)
    print(f"Geschrieben: {MERGED_CSV}")


if __name__ == "__main__":
    main()
