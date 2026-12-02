"""
Data analysis logic for the Nutritional Insights backend.

Kept separate from function_app.py so it can be unit-tested without the
Azure Functions runtime.
"""
import io
import numpy as np
import pandas as pd

MACROS = ["Protein(g)", "Carbs(g)", "Fat(g)"]


def clean_dataset(df: pd.DataFrame) -> pd.DataFrame:
    """Same cleaning rules as Phase 1 (data_analysis.py / lambda_function.py)."""
    df = df.copy()
    df.columns = df.columns.str.strip()
    # strip whitespace from text columns
    for col in ["Diet_type", "Recipe_name", "Cuisine_type"]:
        if col in df.columns:
            df[col] = df[col].astype("string").str.strip()
    # the dataset mixes "Paleo" and "paleo", so diet and cuisine names are lower-cased
    df["Diet_type"] = df["Diet_type"].str.lower()
    if "Cuisine_type" in df.columns:
        df["Cuisine_type"] = df["Cuisine_type"].str.lower()
    # macros -> numeric (bad strings become NaN), then fill with the column mean
    for col in MACROS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df[MACROS] = df[MACROS].fillna(df[MACROS].mean())
    # exact duplicate rows removed (7,806 -> 7,801 in Phase 1)
    df = df.drop_duplicates().reset_index(drop=True)
    # a row without a diet type can't be grouped or charted
    df = df.dropna(subset=["Diet_type"]).reset_index(drop=True)
    # ratio metrics from Phase 1; a zero denominator gives NaN instead of infinity
    df["Protein_to_Carbs_ratio"] = (df["Protein(g)"] / df["Carbs(g)"].replace(0, np.nan)).round(3)
    df["Carbs_to_Fat_ratio"] = (df["Carbs(g)"] / df["Fat(g)"].replace(0, np.nan)).round(3)
    return df


def load_csv_bytes(data: bytes) -> pd.DataFrame:
    return clean_dataset(pd.read_csv(io.BytesIO(data)))


def filter_by_diet(df: pd.DataFrame, diet: str | None) -> pd.DataFrame:
    if diet and diet.lower() not in ("all", ""):
        return df[df["Diet_type"] == diet.lower()]
    return df


def build_insights(df_all: pd.DataFrame, diet: str | None = None, scatter_limit: int = 500) -> dict:
    df = filter_by_diet(df_all, diet)

    avg = df.groupby("Diet_type")[MACROS].mean().round(2)
    bar = {
        "labels": avg.index.tolist(),
        "protein": avg["Protein(g)"].tolist(),
        "carbs": avg["Carbs(g)"].tolist(),
        "fat": avg["Fat(g)"].tolist(),
    }

    sample = df.sample(n=min(scatter_limit, len(df)), random_state=42) if len(df) else df
    scatter = [
        {"diet": d, "protein": round(float(p), 2), "carbs": round(float(c), 2)}
        for d, p, c in zip(sample["Diet_type"], sample["Protein(g)"], sample["Carbs(g)"])
    ]

    corr = df[MACROS].corr().round(3).fillna(0) if len(df) > 1 else pd.DataFrame(0, index=MACROS, columns=MACROS)
    heatmap = {"labels": ["Protein", "Carbs", "Fat"], "matrix": corr.values.tolist()}

    counts = df["Diet_type"].value_counts()
    pie = {"labels": counts.index.tolist(), "values": [int(v) for v in counts.values]}

    top_protein = (
        df.sort_values("Protein(g)", ascending=False)
        .groupby("Diet_type").head(1)[["Diet_type", "Recipe_name", "Protein(g)"]]
        .rename(columns={"Protein(g)": "Protein"})
        .to_dict(orient="records")
    )

    return {
        "bar_chart": bar,
        "scatter_plot": scatter,
        "heatmap": heatmap,
        "pie_chart": pie,
        "top_protein_recipes": top_protein,
        "diet_types": sorted(df_all["Diet_type"].unique().tolist()),
        "record_count": int(len(df)),
    }


def get_recipes(df_all: pd.DataFrame, diet: str | None, page: int, page_size: int) -> dict:
    df = filter_by_diet(df_all, diet)
    total = int(len(df))
    page_size = max(1, min(page_size, 100))
    total_pages = max(1, -(-total // page_size))
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    cols = ["Recipe_name", "Diet_type", *(["Cuisine_type"] if "Cuisine_type" in df.columns else []), *MACROS]
    rows = df.iloc[start:start + page_size][cols].round(2)
    rows.columns = [c.replace("(g)", "") for c in rows.columns]
    return {
        "page": page,
        "page_size": page_size,
        "total_records": total,
        "total_pages": total_pages,
        "recipes": rows.to_dict(orient="records"),
    }


def kmeans(X: np.ndarray, k: int = 3, iters: int = 50, seed: int = 42):
    """Small numpy k-means so the Function App doesn't need scikit-learn."""
    rng = np.random.default_rng(seed)
    centroids = X[rng.choice(len(X), size=k, replace=False)]
    labels = np.zeros(len(X), dtype=int)
    for _ in range(iters):
        dists = np.linalg.norm(X[:, None, :] - centroids[None, :, :], axis=2)
        new_labels = dists.argmin(axis=1)
        new_centroids = np.array([X[new_labels == i].mean(axis=0) if np.any(new_labels == i) else centroids[i] for i in range(k)])
        if np.array_equal(new_labels, labels) and np.allclose(new_centroids, centroids):
            break
        labels, centroids = new_labels, new_centroids
    return labels, centroids


def get_clusters(df_all: pd.DataFrame, diet: str | None, k: int = 3) -> dict:
    df = filter_by_diet(df_all, diet)
    if len(df) < k:
        return {"k": k, "clusters": []}
    X = df[MACROS].to_numpy(dtype=float)
    mu, sd = X.mean(axis=0), X.std(axis=0)
    sd[sd == 0] = 1
    labels, cz = kmeans((X - mu) / sd, k=k)
    centroids = cz * sd + mu
    clusters = []
    for i in range(k):
        p, c, f = centroids[i]
        # label by the macro that is furthest above the dataset average (z-score)
        names = ["protein", "carb", "fat"]
        z = cz[i]
        if z.max() < 0:
            dominant = "Lighter recipes (below average on all macros)"
        else:
            dominant = f"High-{names[int(np.argmax(z))]}"
            if z.min() < -0.5:
                dominant += f", low-{names[int(np.argmin(z))]}"
        members = df[labels == i]
        clusters.append({
            "cluster": i + 1,
            "label": dominant,
            "size": int(len(members)),
            "centroid": {"protein": round(float(p), 2), "carbs": round(float(c), 2), "fat": round(float(f), 2)},
            "diet_mix": {d: int(n) for d, n in members["Diet_type"].value_counts().items()},
        })
    return {"k": k, "clusters": clusters}


# ---------------------------------------------------------------------------
# Phase 3: recipe search and precomputed results
# ---------------------------------------------------------------------------
SORTS = {
    "name": ("Recipe_name", True),
    "protein_desc": ("Protein(g)", False),
    "protein_asc": ("Protein(g)", True),
    "carbs_desc": ("Carbs(g)", False),
    "carbs_asc": ("Carbs(g)", True),
    "fat_desc": ("Fat(g)", False),
    "fat_asc": ("Fat(g)", True),
}


def search_recipes(df_all: pd.DataFrame, diet: str | None = None, q: str | None = None,
                   cuisine: str | None = None, sort: str | None = None,
                   page: int = 1, page_size: int = 10) -> dict:
    """Filter by diet and cuisine, match every keyword in the recipe name or cuisine, sort, paginate."""
    df = filter_by_diet(df_all, diet)
    if cuisine and cuisine.lower() not in ("all", "") and "Cuisine_type" in df.columns:
        df = df[df["Cuisine_type"] == cuisine.lower()]
    if q:
        haystack = df["Recipe_name"].str.lower()
        if "Cuisine_type" in df.columns:
            haystack = haystack + " " + df["Cuisine_type"].fillna("")
        for word in q.lower().split():
            df = df[haystack.loc[df.index].str.contains(word, regex=False, na=False)]
    col, ascending = SORTS.get(sort or "", (None, True))
    if col:
        df = df.sort_values(col, ascending=ascending, kind="stable")
    out = get_recipes(df, None, page, page_size)
    out["filters"] = {"diet": diet or "all", "q": q or "", "cuisine": cuisine or "all", "sort": sort or "default"}
    return out


def build_all_results(df: pd.DataFrame) -> dict[str, dict]:
    """Every chart and cluster result for 'all' and for each diet, keyed by document id."""
    docs = {}
    for diet in ["all", *sorted(df["Diet_type"].unique().tolist())]:
        d = None if diet == "all" else diet
        docs[f"insights:{diet}"] = build_insights(df, d)
        docs[f"clusters:{diet}"] = get_clusters(df, d)
    return docs


def dataset_summary(df: pd.DataFrame) -> dict:
    return {
        "records": int(len(df)),
        "diet_types": sorted(df["Diet_type"].unique().tolist()),
        "cuisines": sorted(df["Cuisine_type"].dropna().unique().tolist()) if "Cuisine_type" in df.columns else [],
    }
