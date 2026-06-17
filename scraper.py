"""
Scraper for course and subject data from the FTN (Faculty of Technical
Sciences) website.

The script loads a list of links to course pages, extracts basic course
information and the list of subjects (using requests/BeautifulSoup), then
for each subject opens its page via Selenium and reads the content of the
tabs (goal, outcome, content, teaching methods).

Usage:
    python scraper.py --course-links data_scraping/course_links.txt \
                       --course-links-with-modules data_scraping/course_links_with_modules.txt \
                       --output data_scraping/course_data.json
"""

import argparse
import json
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException

TAB_IDS = {
    "goal": ("e-n-tabs-title-1111", "e-n-tab-content-1111"),
    "outcome": ("e-n-tabs-title-1113", "e-n-tab-content-1113"),
    "content": ("e-n-tabs-title-1114", "e-n-tab-content-1114"),
    "methods": ("e-n-tabs-title-1115", "e-n-tab-content-1115"),
}

SUBJECT_ANCHOR_ID = "viewPredmetA_00_17_A320"
MODULE_PARAGRAPH_ID = "grupe-stud"
COURSE_NAME_HEADING_CLASS = "elementor-heading-title elementor-size-default"

WAIT_TIMEOUT_SECONDS = 30
REQUEST_TIMEOUT_SECONDS = 10

DEFAULT_COURSE_LINKS_FILE = "data_scraping/course_links.txt"
DEFAULT_COURSE_LINKS_WITH_MODULES_FILE = "data_scraping/course_links_with_modules.txt"
DEFAULT_OUTPUT_FILE = "data_scraping/course_data.json"

logger = logging.getLogger(__name__)

def load_course_links(file_path: str) -> List[str]:
    """Loads the list of links from a text file, one link per line."""
    path = Path(file_path)
    if not path.exists():
        logger.error("Link file does not exist: %s", file_path)
        return []

    with open(file_path, "r") as file:
        return [line.strip() for line in file if line.strip()]

def save_course_data(data: Dict[str, dict], output_path: str) -> None:
    """Saves the collected data to a JSON file, creating the output directory if needed."""
    output_file = Path(output_path)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    with output_file.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


def process_course_link(
    driver: webdriver.Chrome, link: str, has_modules: bool
) -> Optional[Tuple[str, dict]]:
    """Processes a single course link and returns (course_name, data), or None on failure."""
    course_page = fetch_soup(link)
    if course_page is None:
        return None

    course_name = get_course_name(course_page)
    basic_info = get_basic_course_info(course_page)

    if has_modules:
        modules_dict = get_modules(course_page)
        subjects = get_subjects_including_modules(driver, modules_dict, course_page)
    else:
        subjects = get_subjects(driver, course_page)

    return course_name, {**basic_info, "Predmeti": subjects}


def scrape_all_courses(
    driver: webdriver.Chrome,
    simple_links: List[str],
    module_links: List[str],
) -> Dict[str, dict]:
    """Processes all links (with and without modules) and returns the full data dictionary."""
    all_courses_data: Dict[str, dict] = {}

    for link in simple_links:
        result = process_course_link(driver, link, has_modules=False)
        if result:
            course_name, course_data = result
            all_courses_data[course_name] = course_data

    for link in module_links:
        result = process_course_link(driver, link, has_modules=True)
        if result:
            course_name, course_data = result
            all_courses_data[course_name] = course_data

    return all_courses_data


def get_course_name(course_page: BeautifulSoup) -> str:
    """Extracts the course name from the page heading."""
    names = course_page.find_all("h2", class_=COURSE_NAME_HEADING_CLASS)
    return names[1].get_text(strip=True) if len(names) > 1 else "Unknown"


def get_modules(course_page: BeautifulSoup) -> Dict[str, str]:
    """Returns a map of {module_link: module_name} for courses split into modules."""
    modules = course_page.find_all("p", id=MODULE_PARAGRAPH_ID)
    module_dict: Dict[str, str] = {}

    for module in modules:
        a_tag = module.find("a")
        if a_tag:
            href = str(a_tag["href"])
            module_dict[href] = a_tag.get_text(strip=True)

    return module_dict

def extract_subject_links(soup: BeautifulSoup) -> List[Tuple[str, str]]:
    """Returns a list of (subject_name, link) pairs found on the given page."""
    anchors = soup.find_all("a", id=SUBJECT_ANCHOR_ID)
    return [
        (a.text.strip(), str(a["href"]))
        for a in anchors
    ]

def get_subjects(driver: webdriver.Chrome, course_page: BeautifulSoup) -> List[dict]:
    return [
        build_subject(driver, name, link)
        for name, link in extract_subject_links(course_page)
    ]

def get_tab(driver: webdriver.Chrome, wait: WebDriverWait, key: str) -> str:
    """Clicks the tab identified by key in TAB_IDS and returns its content text."""
    button_id, content_id = TAB_IDS[key]

    driver.find_element(By.ID, button_id).click()
    wait.until(EC.presence_of_element_located((By.ID, content_id)))

    return driver.find_element(By.ID, content_id).text

def build_subject(driver: webdriver.Chrome, subject_name: str, link: str)-> Dict[str, str]:
    """Builds the full data dictionary for a single subject."""
    details = retrieve_subject_details(driver, link)
    return {"ime": subject_name, **details}


def get_subjects_including_modules(
    driver: webdriver.Chrome,
    modules_dict: Dict[str, str],
    course_page: BeautifulSoup,
) -> List[dict]:
    """Returns the list of subjects for a course with modules, deduplicating per module."""
    subjects: List[dict] = []

    for name, link in extract_subject_links(course_page):
        if link not in modules_dict:
            subjects.append(build_subject(driver, name, link))
            continue

        module_soup = fetch_soup(link)
        if module_soup is None:
            logger.warning("Module failed to load, skipping: %s", link)
            continue

        seen_names = set()
        for module_name, module_link in extract_subject_links(module_soup):
            if module_name in seen_names:
                continue
            seen_names.add(module_name)
            subjects.append(build_subject(driver, module_name, module_link))

    return subjects


def retrieve_subject_details(driver: webdriver.Chrome, link: str) -> Dict[str, str]:
    """Opens the subject page and reads the content of all four tabs."""
    driver.get(link)
    wait = WebDriverWait(driver, WAIT_TIMEOUT_SECONDS)

    try:
        return {
            "cilj": get_tab(driver, wait, "goal"),
            "ishod": get_tab(driver, wait, "outcome"),
            "sadrzaj": get_tab(driver, wait, "content"),
            "metode_izvodjenja_nastave": get_tab(driver, wait, "methods"),
        }
    except TimeoutException as exc:
        logger.error("Tab did not load in time for %s: %s", link, exc)
        return {"cilj": "", "ishod": "", "sadrzaj": "", "metode_izvodjenja_nastave": ""}

def get_basic_course_info(soup: BeautifulSoup) -> Dict[str, str] :
    """Extracts basic course info (key/value pairs from the info panels)."""
    panels = soup.find_all("div", class_="panel-body")
    panel_data: Dict[str, str] = {}

    for panel in panels:
        for p in panel.find_all("p"):
            strong_tags = p.find_all("strong")
            if len(strong_tags) >= 2:
                key = strong_tags[0].get_text(strip=True)
                value = strong_tags[1].get_text(strip=True)
                panel_data[key] = value
    return panel_data

def fetch_soup(url: str, timeout: int = REQUEST_TIMEOUT_SECONDS) -> Optional[BeautifulSoup]:
    """Fetches a page and returns a BeautifulSoup object, or None on failure."""
    try:
        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
    except requests.RequestException as exc:
        logger.error("Error fetching page %s: %s", url, exc)
        return None

    return BeautifulSoup(response.text, "html.parser")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scrapes course and subject data from the FTN website."
    )
    parser.add_argument(
        "--course-links",
        default=DEFAULT_COURSE_LINKS_FILE,
        help="Path to the file with links to courses without modules.",
    )
    parser.add_argument(
        "--course-links-with-modules",
        default=DEFAULT_COURSE_LINKS_WITH_MODULES_FILE,
        help="Path to the file with links to courses that have modules.",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT_FILE,
        help="Path to the output JSON file.",
    )
    parser.add_argument(
        "--no-headless",
        action="store_true",
        help="Run the browser with a visible UI (useful for debugging).",
    )
    return parser.parse_args()

def create_driver(headless: bool = True) -> webdriver.Chrome:
    """Creates and configures a Chrome WebDriver instance."""
    options = webdriver.ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    return webdriver.Chrome(options=options)

def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
    )

    args = parse_args()

    simple_links = load_course_links(args.course_links)
    module_links = load_course_links(args.course_links_with_modules)

    driver = create_driver(headless=not args.no_headless)
    try:
        all_courses_data = scrape_all_courses(driver, simple_links, module_links)
    finally:
        driver.quit()

    save_course_data(all_courses_data, args.output)
    logger.info("DONE - Data saved to %s", args.output)


if __name__ == "__main__":
    main()
