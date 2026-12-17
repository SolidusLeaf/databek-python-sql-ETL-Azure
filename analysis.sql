-- 1 question: What is the percentage of each status in the abituriyent_2024 table?
WITH counts AS (
    SELECT COUNT(*) AS total_count FROM abituriyent_2024
)
SELECT status, ROUND(100.0*COUNT(*)/(SELECT total_count FROM counts), 2) AS percentage 
FROM abituriyent_2024
GROUP BY status


-- Query shows that 88.19% of applicantions were not admitted, 9.17% were admitted on a contract and 2.63% on a state grant.

-- Due to rounding errors (such as rounding them separately), the total percentage may not equal exactly 100%.


-- Proof with rounding (uncomment to check)

-- ;WITH status_counts AS (
--     SELECT status, COUNT(*) AS total_count
--     FROM abituriyent_2024
--     GROUP BY status
-- ), total_counts AS (
--     SELECT COUNT(*) AS total
--     FROM abituriyent_2024
-- ), percentage_counts AS (
--     SELECT status, ROUND(100.0*total_count/(SELECT total FROM total_counts), 2) AS percentage
--     FROM status_counts
--  )

--  SELECT ROUND(SUM(percentage),2) FROM percentage_counts 


--Proof without rounding

-- ;WITH status_counts AS (
--     SELECT status, COUNT(*) AS total_count
--     FROM abituriyent_2024
--     GROUP BY status
-- ), total_counts AS (
--     SELECT COUNT(*) AS total
--     FROM abituriyent_2024
-- ), percentage_counts AS (
--     SELECT status, 100.0*total_count /(SELECT total FROM total_counts) AS percentage
--     FROM status_counts
--  )

--  SELECT SUM(percentage) FROM percentage_counts

-- Further analysis showed that changing data types doesn't remove the gap, because each share is rounded separately.
-- Assigning the leftover 0.01% to the largest group (Yiqilgan → 88.20) would make the total exactly 100.00%




-- 2 question: Which university has the highest average score among students admitted on a state grant?

;SELECT university, ROUND(AVG(score), 2) AS avg_score, COUNT(*) AS total_students
FROM abituriyent_2024
WHERE status = 'Grant' 
GROUP BY university
HAVING COUNT(*) >= 100
ORDER BY avg_score DESC

-- The university with highest average score among students admitted on a state grant is 
-- "Samarqand davlat chet tillar instituti" with average of 168.84 with 468 students

-- By checking the results without the HAVING clause, there were some universities that had faculties with only a few students admitted
-- (sometimes even with 2 students only) while the university without the faculty had higher number of students admitted on a state grant.
-- Their average scores were higher due to the small sample size, so it's filtered by having at least 100 students 
-- So it's "competitive" to compare universities with a larger number of students admitted on a state grant.  

--3 question: For a specific field (e.g., "Economics"), 
-- who is the applicant with the highest score who failed to secure a spot 
-- (i.e., ended up in the "secondary" or non-admitted category)? 
-- (Note: In some fields, even a very high score may not be sufficient for admission.)
;
-- Chosen field: "Yurisprudensiya" (Law)

SELECT TOP(5) applicant_id, full_name, MAX(score) AS max_score
FROM abituriyent_2024
WHERE status = 'Yiqilgan' AND direction = 'Yurisprudensiya'
GROUP BY applicant_id, full_name
ORDER BY max_score DESC



-- Query shows that the applicant with the highest score who failed to 
-- secure a spot in the "Yurisprudensiya" field is 'XOLMAMATOV A. B.' with a score of 214.8.

-- Bonus that answers different question:
-- Which applicants have the highest scores in their respective fields but were not admitted, 
--and how do their scores compare to the highest admitted scores in those fields?
;
WITH highest_score_failed AS (
    SELECT direction, MAX(score) AS max_score
    FROM abituriyent_2024
    WHERE status = 'Yiqilgan'
    GROUP BY direction
), highest_score_admitted AS (
    SELECT direction, MAX(score) AS max_score
    FROM abituriyent_2024
    WHERE status != 'Yiqilgan'
    GROUP BY direction
)

SELECT a.applicant_id, a.full_name AS highest_failed_applicant, hsf.direction, hsf.max_score AS highest_failed_score, hsa.max_score AS highest_admitted_score
FROM highest_score_failed hsf
JOIN highest_score_admitted hsa ON hsf.direction = hsa.direction
JOIN abituriyent_2024 a ON hsf.direction = a.direction AND hsf.max_score = a.score AND a.status = 'Yiqilgan'
WHERE hsf.max_score > hsa.max_score
ORDER BY highest_failed_score DESC

-- Judging by the results, the applicants with highest scores not necessarily secure a spot in their field of choice: 
-- for example 'ORÍNBAEV A. B.' with 'Yurisprudensiya' direction and score of 192.7 with status 'Grant' was admitted.
-- Which is lower than (5565525) 'XOLMAMATOV A. B.' score

-- SELECT applicant_id, direction, full_name, score, status FROM abituriyent_2024
-- WHERE full_name = 'ORÍNBAEV A. B.' AND direction = 'Yurisprudensiya' 


-- 4 question: To what extent does the language of instruction affect the outcomes? 
-- Compare the state grant quotas for Uzbek-language and Russian-language groups.


SELECT language,
       COUNT(*) AS total_students,
       SUM(CASE WHEN status IN ('Kontrakt', 'Grant') THEN 1 ELSE 0 END) AS admitted_students,
       SUM(CASE WHEN status = 'Grant' THEN 1 ELSE 0 END) AS grant_students,
       ROUND(
        100.0 * SUM(CASE WHEN status = 'Grant' THEN 1 ELSE 0 END) /
        SUM(CASE WHEN status IN ('Kontrakt', 'Grant') THEN 1 ELSE 0 END)
        ,2) AS grant_rate
FROM abituriyent_2024
WHERE language IN ('O''zbekcha', N'Русский')
GROUP BY language;


-- Among admitted applicants, 22.74% of the Uzbek-language group received a state grant versus 14.20% of 
-- the Russian-language group: a gap of 8.54 percentage points. In other words, an admitted Uzbek-group applicant 
-- was more likely to get a "Grant" seat instead of paying a "Kontrakt". This shows the two groups' results differ,
-- but not that language itself causes the difference, because the two groups may apply to different universities and directions, 
-- each with its own number of grant seats, so the gap may reflect where the seats are rather than the language itself.
