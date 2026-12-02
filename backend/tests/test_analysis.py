import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import analysis  # noqa: E402


def sample_df():
    raw = pd.DataFrame({
        "Diet_type": ["Keto", "keto ", "vegan", "vegan", "paleo", "paleo", "dash"],
        "Recipe_name": ["A", "B", "C", "D", "E", "F", "G"],
        "Cuisine_type": ["american", "french", "indian", "italian", "american", "mexican", "asian"],
        "Protein(g)": [50, 40, 10, None, 60, 55, 20],
        "Carbs(g)": [5, 8, 80, 70, 10, 12, 50],
        "Fat(g)": [60, 55, 10, 12, 30, 28, 15],
    })
    return analysis.clean_dataset(raw)


def test_cleaning_normalises_and_fills():
    df = sample_df()
    assert set(df["Diet_type"]) == {"keto", "vegan", "paleo", "dash"}
    assert df["Protein(g)"].isna().sum() == 0
    # missing protein filled with the column mean (Phase 1 rule): mean of 50,40,10,60,55,20 = 39.17
    assert round(df.loc[df["Recipe_name"] == "D", "Protein(g)"].iloc[0], 2) == 39.17


def test_exact_duplicates_removed():
    raw = pd.DataFrame({"Diet_type": ["keto", "Keto"], "Recipe_name": ["A", "A"], "Cuisine_type": ["x", "x"],
                        "Protein(g)": [1, 1], "Carbs(g)": [2, 2], "Fat(g)": [3, 3]})
    assert len(analysis.clean_dataset(raw)) == 1


def test_insights_shapes():
    out = analysis.build_insights(sample_df())
    assert len(out["bar_chart"]["labels"]) == 4
    assert len(out["heatmap"]["matrix"]) == 3
    assert sum(out["pie_chart"]["values"]) == 7
    assert out["record_count"] == 7


def test_filter_and_pagination():
    df = sample_df()
    assert analysis.build_insights(df, "keto")["record_count"] == 2
    page = analysis.get_recipes(df, None, page=2, page_size=3)
    assert page["total_pages"] == 3 and len(page["recipes"]) == 3


def test_clusters():
    out = analysis.get_clusters(sample_df(), None, k=3)
    assert len(out["clusters"]) == 3
    assert sum(c["size"] for c in out["clusters"]) == 7
