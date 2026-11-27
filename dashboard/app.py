from pathlib import Path

import altair as alt
import duckdb
import streamlit as st

WH = Path(__file__).resolve().parent.parent / "data" / "warehouse"
TABLES = ["dim_department", "dim_member", "dim_paper",
          "fact_paper_activity", "fact_posts", "fact_comment", "fact_follow"]

st.set_page_config(page_title="Research analytics", layout="wide")
if not (WH / "fact_posts.parquet").exists():
    st.error("Warehouse not found. Run: python pipeline\\build_warehouse.py")
    st.stop()


@st.cache_resource
def get_con():
    con = duckdb.connect()
    for t in TABLES:
        path = (WH / f"{t}.parquet").as_posix()
        con.execute(f"CREATE VIEW {t} AS SELECT * FROM read_parquet('{path}')")
    return con


@st.cache_data(show_spinner=False)
def q(sql, params=()):
    return get_con().cursor().execute(sql, list(params)).df()


def heatmap(df, x, y, value):
    return alt.Chart(df).mark_rect().encode(
        x=alt.X(f"{x}:N", title=None),
        y=alt.Y(f"{y}:N", title=None),
        color=alt.Color(f"{value}:Q", scale=alt.Scale(scheme="blues")),
        tooltip=[x, y, value]).properties(height=320)


st.title("Chanakya Research Commons: research analytics")
depts = q("SELECT department FROM dim_department ORDER BY department")["department"].tolist()
tab1, tab2, tab3, tab4, tab5 = st.tabs(
    ["Overview", "Topics by department", "Collaboration", "Papers", "Drill-down"])

# ---------------------------------------------------------------- overview
with tab1:
    k = q("""SELECT (SELECT COUNT(*) FROM dim_member) AS members,
                    (SELECT COUNT(*) FROM fact_paper_activity
                      WHERE event_type = 'save') AS saves,
                    (SELECT COUNT(*) FROM fact_posts WHERE NOT is_comment) AS posts,
                    (SELECT COUNT(*) FROM fact_posts WHERE is_comment) AS comments""").iloc[0]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Members", int(k["members"]))
    c2.metric("Library saves", int(k["saves"]))
    c3.metric("Posts", int(k["posts"]))
    c4.metric("Comments", int(k["comments"]))
    trend = q("""SELECT date_trunc('week', day) AS week, kind, COUNT(*) AS n FROM (
                     SELECT day, event_type AS kind FROM fact_paper_activity
                     UNION ALL
                     SELECT day, CASE WHEN is_comment THEN 'comment' ELSE 'post' END
                     FROM fact_posts)
                 GROUP BY 1, 2 ORDER BY 1""")
    st.subheader("Weekly engagement")
    st.line_chart(trend.pivot(index="week", columns="kind", values="n").fillna(0))
    st.caption("The first and last weeks are partial, so they look low.")

# ------------------------------------------------------ topics by department
with tab2:
    choice = st.selectbox("Department", ["All"] + depts, key="t2")
    by_month = q("""SELECT date_trunc('month', a.day) AS month, p.area, COUNT(*) AS saves
                    FROM fact_paper_activity a
                    JOIN dim_member m ON m.user_id = a.user_id
                    JOIN dim_department d ON d.department_id = m.department_id
                    JOIN dim_paper p ON p.paper_id = a.paper_id
                    WHERE a.event_type = 'save' AND (? = 'All' OR d.department = ?)
                    GROUP BY 1, 2 ORDER BY 1""", (choice, choice))
    st.subheader("Saves per month by research topic")
    st.bar_chart(by_month, x="month", y="saves", color="area")
    heat = q("""SELECT d.department, p.area, COUNT(*) AS saves
                FROM fact_paper_activity a
                JOIN dim_member m ON m.user_id = a.user_id
                JOIN dim_department d ON d.department_id = m.department_id
                JOIN dim_paper p ON p.paper_id = a.paper_id
                WHERE a.event_type = 'save' GROUP BY 1, 2""")
    st.subheader("Saves by department and topic")
    st.altair_chart(heatmap(heat, "area", "department", "saves"))

# ----------------------------------------------------------- collaboration
with tab3:
    kind = st.radio("Interaction", ["Comments", "Follows"], horizontal=True)
    table = "fact_comment" if kind == "Comments" else "fact_follow"
    mat = q(f"""SELECT d1.department AS from_dept, d2.department AS to_dept, COUNT(*) AS n
                FROM {table} f
                JOIN dim_member m1 ON m1.user_id = f.from_user
                JOIN dim_member m2 ON m2.user_id = f.to_user
                JOIN dim_department d1 ON d1.department_id = m1.department_id
                JOIN dim_department d2 ON d2.department_id = m2.department_id
                GROUP BY 1, 2""")
    total = int(mat["n"].sum())
    cross = int(mat[mat.from_dept != mat.to_dept]["n"].sum())
    st.metric(f"{kind} that cross department lines",
              f"{cross / total:.0%}" if total else "n/a")
    st.altair_chart(heatmap(mat, "to_dept", "from_dept", "n"))
    st.caption("Rows are the department that acted, columns the department it was directed at.")

# ------------------------------------------------------------------ papers
with tab4:
    saved = q("""SELECT p.paper_id, p.title, p.area,
                        COUNT(DISTINCT a.user_id) AS members_saved
                 FROM fact_paper_activity a
                 JOIN dim_paper p ON p.paper_id = a.paper_id
                 WHERE a.event_type = 'save'
                 GROUP BY 1, 2, 3 ORDER BY members_saved DESC, p.title LIMIT 10""")
    st.subheader("Most saved papers")
    st.dataframe(saved.drop(columns="paper_id"), hide_index=True)
    discussed = q("""SELECT p.paper_id, p.title, p.area,
                            COUNT(DISTINCT r.post_id) AS posts, COUNT(c.post_id) AS comments
                     FROM fact_posts r
                     JOIN dim_paper p ON p.paper_id = r.paper_id
                     LEFT JOIN fact_posts c ON c.root_id = r.post_id AND c.is_comment
                     WHERE NOT r.is_comment
                     GROUP BY 1, 2, 3 ORDER BY comments DESC, p.title LIMIT 10""")
    st.subheader("Most discussed papers")
    st.dataframe(discussed.drop(columns="paper_id"), hide_index=True)

# --------------------------------------------------------------- drill-down
with tab5:
    st.caption("University, then department, then topic, then member.")
    level1 = q("""SELECT d.department, COUNT(DISTINCT m.user_id) AS members,
                         COUNT(*) FILTER (WHERE a.event_type = 'save') AS saves,
                         COUNT(*) FILTER (WHERE a.event_type = 'view') AS views
                  FROM dim_department d
                  JOIN dim_member m ON m.department_id = d.department_id
                  LEFT JOIN fact_paper_activity a ON a.user_id = m.user_id
                  GROUP BY d.department ORDER BY saves DESC""")
    st.subheader("University")
    st.dataframe(level1, hide_index=True)
    dept = st.selectbox("Department", depts, key="dd_dept")
    level2 = q("""SELECT p.area AS topic,
                         COUNT(*) FILTER (WHERE a.event_type = 'save') AS saves,
                         COUNT(*) FILTER (WHERE a.event_type = 'view') AS views
                  FROM fact_paper_activity a
                  JOIN dim_member m ON m.user_id = a.user_id
                  JOIN dim_department d ON d.department_id = m.department_id
                  JOIN dim_paper p ON p.paper_id = a.paper_id
                  WHERE d.department = ? GROUP BY 1 ORDER BY saves DESC""", (dept,))
    st.subheader(f"{dept}: topics")
    st.dataframe(level2, hide_index=True)
    if len(level2):
        topic = st.selectbox("Topic", level2["topic"].tolist(), key="dd_topic")
        level3 = q("""WITH act AS (
                          SELECT a.user_id,
                                 COUNT(*) FILTER (WHERE a.event_type = 'save') AS saves,
                                 COUNT(*) FILTER (WHERE a.event_type = 'view') AS views
                          FROM fact_paper_activity a
                          JOIN dim_paper p ON p.paper_id = a.paper_id
                          WHERE p.area = ? GROUP BY a.user_id),
                      pst AS (
                          SELECT user_id, COUNT(*) AS posts FROM fact_posts
                          WHERE NOT is_comment AND area = ? GROUP BY user_id)
                      SELECT m.full_name AS member, m.role,
                             COALESCE(act.saves, 0) AS saves,
                             COALESCE(act.views, 0) AS views,
                             COALESCE(pst.posts, 0) AS posts
                      FROM dim_member m
                      JOIN dim_department d ON d.department_id = m.department_id
                      LEFT JOIN act ON act.user_id = m.user_id
                      LEFT JOIN pst ON pst.user_id = m.user_id
                      WHERE d.department = ?
                      ORDER BY saves DESC, posts DESC""", (topic, topic, dept))
        st.subheader(f"{dept}, {topic}: members")
        st.dataframe(level3, hide_index=True)