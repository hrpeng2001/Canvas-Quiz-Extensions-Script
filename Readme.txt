Canvas Quiz Extensions Script
=============================
This script is written most by ChatGPT, but checked and modified only a little bit by me. Please use with cautious. I would recommend testing with a small group of students and verifing results 
before applying changes broadly. The author(s) assume no responsibility for errors or unexpected 
outcomes.
Author: ChatGPT
Edited by Hongrui Peng 
=============================

Purpose
-------
This script uses the Canvas API to batch-apply quiz extensions 
for students in a Classic Quiz. Supported parameters include:
- extra_time (extra minutes allowed per attempt)
- extra_attempts (additional attempts allowed)
- manually_unlocked (unlock quiz for student)
- end_at (new due/close time, ISO8601 format, e.g. 2025-09-01T12:00:00Z) !! This is an untested function

Note: Only works with Classic Quizzes, not New Quizzes.

Setup
-----
0. Export CANVAS_BASE_URL
    (e.g., for UT)
   - export CANVAS_BASE_URL="https://utexas.instructure.com"

1. Get API Token
   - Log in to Canvas > Account > Settings > Approved Integrations
   - Generate an Access Token
   - Export it as an environment variable:
     export CANVAS_API_TOKEN="your_token_here"

2. Find course_id and quiz_id
   - From course URL, e.g.:
     https://<canvas-domain>/courses/1426563/quizzes/2057329
     course_id = 1426563
     quiz_id   = 2057329

3. Prepare CSV file
   - Must include student identifier and extension values
   - Example:
     login_id,extra_time
     student1@school.edu,10
     student2@school.edu,20
     (for UT, login_id is eid)
     (information about login_id can be found under "people" on Canvas web page)

   - Supported student identifier fields:
     login_id / sis_user_id / user_id
   - Optional columns:
     extra_attempts, manually_unlocked, end_at

Usage
-----
Run the script as follows:

  python canvas_quiz_extensions.py \
    --course 1426563 \
    --quiz 2057329 \
    --csv extensions_template.csv \
    --id-type login_id

Arguments:
  --course    Course ID
  --quiz      Quiz ID
  --csv       Path to CSV file
  --id-type   Identifier type: login_id / sis_user_id / user_id

Output
------
- The script will process CSV rows in chunks and send requests to Canvas.
- Logs will show successes and failures.
- A summary CSV will be written as:
  extensions_result_quiz_<quiz_id>.csv

Dry Run Mode
------------
If you want to check CSV parsing and API preparation without 
actually modifying anything in Canvas, add the `--dry-run` flag:

  python canvas_quiz_extensions.py \
    --course 1426563 \
    --quiz 2057329 \
    --csv extensions_template.csv \
    --id-type login_id \
    --dry-run

Common Issues
-------------
- Success=0, Failures=N
  Likely cause: identifier type mismatch. Verify the column name 
  in your CSV matches the --id-type argument.

- UnicodeDecodeError
  Ensure CSV file is saved with UTF-8 encoding.

- Rate limiting
  Canvas API enforces request limits. The script already batches 
  requests to reduce this risk.