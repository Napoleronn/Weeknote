# Weeknote

A simple weekly meal and training planner.

## Features
- Monday–Sunday weekly view
- Breakfast, Lunch, Dinner, Snacks, Training and daily Calories categories
- Plain-text entries with a simple edit dialog
- Automatic saving in the current browser
- Grocery list with free-text items, checkboxes, strike-through and remove controls
- Editable common-food macro reference table (kcal, protein, carbs and fat)
- Daily calorie cells that total multiple amounts entered with + or on separate lines
- JSON backup export and import, including grocery items
- Responsive layout for desktop and mobile
- Installable progressive web app with offline caching

## Privacy and storage
Entries stay in local browser storage and are not sent to a server. Each device has its own entries; use Export Backup and Import Backup to transfer them manually.

## Hosting
This is a static website. In the repository's Settings → Pages, choose **Deploy from a branch**, select **main** and **/(root)**, then Save. GitHub Pages will publish the site from the repository root.

## Weekly offers
- A GitHub Actions workflow checks Albert Heijn's permanent Bonus folder overview and refreshes its public national Bonus offers daily. It also fetches Jumbo, Lidl and ALDI promotions from PrijsProfeet's free public endpoint.
- Weeknote matches the downloaded offer names against unchecked grocery-list items in the browser. The grocery list remains in the user's local browser storage and is not uploaded by the matching feature.
- The personal Bonus Box is not included. Matching is name-based and labels close matches as possible matches.
- AH data is published in `data/ah-offers.json`; Jumbo, Lidl and ALDI data is published in `data/other-offers.json`. The PrijsProfeet endpoint needs no account or API key, and its source is credited in the Weekly Offers section.
