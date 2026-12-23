-- SQLite / D1. Bind :start to the first full JST day under the new design.
-- cohort(entity_id) must contain the fixed, pre-registered set of pages.
WITH RECURSIVE days(i) AS (SELECT -14 UNION ALL SELECT i+1 FROM days WHERE i<13),
views AS (
 SELECT day, count(*) n FROM page_views WHERE entity_id IN (SELECT entity_id FROM cohort)
 AND day BETWEEN date(:start,'-14 days') AND date(:start,'+13 days') GROUP BY day
), human AS (
 SELECT date(v.created_at,'+9 hours') day, count(*) n FROM votes v JOIN tags t ON t.id=v.tag_id
 WHERE v.is_bot=0 AND v.import_id IS NULL AND t.entity_id IN (SELECT entity_id FROM cohort)
 AND date(v.created_at,'+9 hours') BETWEEN date(:start,'-14 days') AND date(:start,'+13 days')
 GROUP BY 1
), daily AS (
 SELECT i,date(:start,i||' days') day FROM days
)
SELECT i,daily.day,coalesce(views.n,0) AS views,coalesce(human.n,0) AS human_votes,
 100.0*coalesce(human.n,0)/nullif(views.n,0) AS votes_per_100
FROM daily LEFT JOIN views USING(day) LEFT JOIN human USING(day) ORDER BY i;
