from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import os
import re
import time
from threading import Thread
from tkinter import StringVar, Tk, messagebox
from tkinter import ttk

from selenium import webdriver
from selenium.common.exceptions import (
    InvalidSessionIdException,
    NoSuchWindowException,
    SessionNotCreatedException,
    TimeoutException,
    WebDriverException,
    ElementClickInterceptedException
)
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


IRCTC_URL = "https://www.irctc.co.in/nget/train-search"
DEFAULT_WAIT_SECONDS = 30
POST_LOGIN_WAIT_SECONDS = 240
SUBMIT_SPIN_SECONDS = 0.05
BRAVE_CANDIDATE_PATHS = [
    Path(r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"),
    Path(r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe"),
]
LOCAL_APPDATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
BRAVE_PROFILE_DIR = LOCAL_APPDATA_DIR / "IRCTCBookingAssistant" / "brave-profile"

CLASS_ALIASES = {
    "ALL": "All Classes", "ALL CLASSES": "All Classes", "1A": "AC First Class (1A)",
    "2A": "AC 2 Tier (2A)", "3A": "AC 3 Tier (3A)", "3E": "AC 3 Economy (3E)",
    "CC": "AC Chair car (CC)", "EC": "Exec. Chair Car (EC)", "EA": "Anubhuti Class (EA)",
    "EV": "Vistadome AC (EV)", "FC": "First Class (FC)", "SL": "Sleeper (SL)",
    "VC": "Vistadome Chair Car (VC)", "VS": "Vistadome Non AC (VS)", "2S": "Second Sitting (2S)",
}

QUOTA_ALIASES = {
    "GN": "GENERAL", "GENERAL": "GENERAL", "LD": "LADIES", "LADIES": "LADIES",
    "SS": "LOWER BERTH/SR.CITIZEN", "LOWER BERTH": "LOWER BERTH/SR.CITIZEN",
    "LOWER BERTH/SR.CITIZEN": "LOWER BERTH/SR.CITIZEN", "HP": "PERSON WITH DISABILITY",
    "PERSON WITH DISABILITY": "PERSON WITH DISABILITY", "DP": "DUTY PASS",
    "DUTY PASS": "DUTY PASS", "TQ": "TATKAL", "TATKAL": "TATKAL",
    "PT": "PREMIUM TATKAL", "PREMIUM TATKAL": "PREMIUM TATKAL",
}

GENDER_ALIASES = {
    "M": "Male", "MALE": "Male", "F": "Female", "FEMALE": "Female",
    "T": "Transgender", "TG": "Transgender", "TRANSGENDER": "Transgender",
}

BERTH_ALIASES = {
    "NP": "No Preference", "NO PREFERENCE": "No Preference", "LB": "Lower Berth",
    "LOWER BERTH": "Lower Berth", "MB": "Middle Berth", "MIDDLE BERTH": "Middle Berth",
    "UB": "Upper Berth", "UPPER BERTH": "Upper Berth", "SL": "Side Lower",
    "SIDE LOWER": "Side Lower", "SU": "Side Upper", "SIDE UPPER": "Side Upper",
    "WS": "Window Side", "WINDOW SIDE": "Window Side",
}

@dataclass
class PassengerDetails:
    name: str
    age: str
    gender: str
    berth_preference: str = "No Preference"
    country: str = "India"

@dataclass
class BookingDetails:
    user_id: str
    password: str
    train_no: str
    from_station: str
    to_station: str
    journey_date: str
    travel_class: str
    quota: str
    passenger: PassengerDetails
    submit_time: str | None = None

class IRCTCBraveAutomation:
    def __init__(self, details: BookingDetails, status_callback):
        self.details = details
        self.status_callback = status_callback
        self.browser: webdriver.Chrome | None = None
        self.wait: WebDriverWait | None = None
        self.current_window_handle: str | None = None

    def run(self) -> None:
        try:
            self._set_status("Opening Brave...")
            self.browser = self._create_browser()
            self.wait = WebDriverWait(self.browser, DEFAULT_WAIT_SECONDS)
            self.current_window_handle = self.browser.current_window_handle
            self.browser.get(IRCTC_URL)

            self._open_login_dialog()
            self._fill_login_form()
            self._submit_login_and_wait()
            self._fill_search_form()
            self._open_requested_train()
        except SessionNotCreatedException as error:
            raise RuntimeError("Brave could not start for Selenium. Close any old Brave windows and try again.") from error
        except (NoSuchWindowException, InvalidSessionIdException) as error:
            raise RuntimeError("Brave was closed or its active tab disappeared during automation.") from error
        except TimeoutException as error:
            raise RuntimeError("IRCTC did not load the expected controls in time. The page may have changed again.") from error
        except WebDriverException as error:
            raise RuntimeError(self._friendly_webdriver_error(error)) from error

    # --- Robust Clicking & Interaction Methods ---
    def _wait_for_overlay(self):
        """Waits for IRCTC loading spinners and overlays to disappear."""
        try:
            WebDriverWait(self.browser, 5).until(
                EC.invisibility_of_element_located((By.CSS_SELECTOR, ".ui-widget-overlay, .ngx-spinner-overlay, .loading"))
            )
        except TimeoutException:
            pass

    def _safe_click(self, element: WebElement) -> None:
        """Scrolls element to the center to avoid headers, waits for overlays, and attempts to click."""
        self._wait_for_overlay()
        self.browser.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
        time.sleep(0.3)  # Brief pause to allow UI elements to shift
        try:
            element.click()
        except ElementClickInterceptedException:
            # Fallback to JS click if a sticky header or invisible overlay still intercepts
            self.browser.execute_script("arguments[0].click();", element)
    # ---------------------------------------------

    def _open_login_dialog(self) -> None:
        self._set_status("Opening the current IRCTC login dialog...")
        login_button = self._wait_for_clickable(By.XPATH, "//a[contains(normalize-space(), 'LOGIN / REGISTER')]")
        self._safe_click(login_button)
        self.wait.until(lambda driver: self._visible_elements(By.CSS_SELECTOR, "input[placeholder='User Name']"))

    def _fill_login_form(self) -> None:
        self._set_status("Filling login details...")
        self._type_css("input[placeholder='User Name']", self.details.user_id)
        self._type_css("input[placeholder='Password']", self.details.password)

    def _submit_login_and_wait(self) -> None:
        self._set_status("Submitting login details...")
        sign_in_btn = self._wait_for_clickable(By.XPATH, "//button[contains(normalize-space(), 'SIGN IN')]")
        self._safe_click(sign_in_btn)
        self._set_status(
            "If IRCTC shows captcha or OTP after sign in, complete it manually in Brave. The script will continue after login completes."
        )
        deadline = time.time() + POST_LOGIN_WAIT_SECONDS
        while time.time() < deadline:
            self._switch_to_live_window()
            if not self._visible_elements(By.CSS_SELECTOR, "input[placeholder='User Name']"):
                return
            time.sleep(1)
        raise TimeoutException("Login was not completed within the allowed time.")

    def _fill_search_form(self) -> None:
        self._set_status("Filling the current IRCTC search form...")
        self._type_station("origin", self.details.from_station)
        self._type_station("destination", self.details.to_station)
        self._replace_text_css("p-calendar#jDate input", self.details.journey_date)
        self._select_dropdown_value("journeyClass", self._normalize_class(self.details.travel_class))
        self._select_dropdown_value("journeyQuota", self._normalize_quota(self.details.quota))
        self._wait_until_submit_time_if_needed()
        
        search_btn = self._wait_for_clickable(By.XPATH, "//app-jp-input//button[contains(normalize-space(), 'Search Trains')]")
        self._safe_click(search_btn)
        self.wait.until(EC.url_contains("/booking/train-list"))
        self._set_status("Train list loaded in Brave.")

    def _open_requested_train(self) -> None:
        train_no = self._normalized_train_number()
        self._set_status(f"Looking for train {train_no}...")
        card = self.wait.until(
            EC.visibility_of_element_located(
                (By.XPATH, f"//app-train-avl-enq[.//strong[contains(normalize-space(), '({train_no})')]]")
            )
        )
        self.browser.execute_script("arguments[0].scrollIntoView({block: 'center'});", card)
        time.sleep(1)

        desired_class = self._normalize_class(self.details.travel_class)
        self._select_result_class_and_date(card, desired_class)

        book_button = self._book_button(card)
        self._safe_click(book_button)
        time.sleep(2)
        self._confirm_yes_if_present()
        self._complete_passenger_and_payment_flow()

    def _select_result_class_and_date(self, card: WebElement, desired_class: str) -> None:
        if desired_class == "All Classes":
            raise RuntimeError("Choose a specific Class such as SL, 3A, or 2A so the train-list page can select the correct booking option.")

        self._set_status(f"Selecting class {desired_class}...")
        class_box = self._initial_class_box(card, desired_class)
        self._safe_click(class_box)

        target_tab_xpath = f".//li[@role='tab'][.//span[contains(normalize-space(), '{desired_class}')]]"
        target_tab = self.wait.until(lambda driver: card.find_element(By.XPATH, target_tab_xpath))
        self.wait.until(lambda driver: target_tab.get_attribute("aria-selected") == "true")

        desired_date = self._journey_date_label()
        self._set_status(f"Selecting journey date {desired_date}...")
        date_tile = self._availability_tile(card, desired_date)
        tile_text = " ".join(date_tile.text.split()).upper()
        
        if "REGRET" in tile_text:
            raise RuntimeError(f"The selected train and class show REGRET on {desired_date}. Choose another class or another train.")
            
        self._safe_click(date_tile)
        self.wait.until(lambda driver: "disable-book" not in self._book_button(card).get_attribute("class"))

    def _initial_class_box(self, card: WebElement, desired_class: str) -> WebElement:
        for option in card.find_elements(By.CSS_SELECTOR, "div.pre-avl"):
            option_text = " ".join(option.text.split())
            if desired_class.lower() in option_text.lower():
                return option
        raise RuntimeError(f"Train {self._normalized_train_number()} was found, but class '{desired_class}' is not shown on its card.")

    def _availability_tile(self, card: WebElement, desired_date: str) -> WebElement:
        xpath = f".//td[contains(@class,'link')]//div[contains(@class,'pre-avl')][.//strong[contains(normalize-space(), '{desired_date}')]]"
        try:
            return card.find_element(By.XPATH, xpath)
        except Exception as error: 
            raise RuntimeError(f"The selected class is expanded, but the journey date tile '{desired_date}' was not found.") from error

    def _book_button(self, card: WebElement) -> WebElement:
        return card.find_element(By.XPATH, ".//button[contains(normalize-space(), 'Book Now')]")

    def _journey_date_label(self) -> str:
        journey_date = datetime.strptime(self.details.journey_date, "%d/%m/%Y")
        return journey_date.strftime("%a, %d %b")

    def _confirm_yes_if_present(self) -> None:
        yes_buttons = self._visible_elements(
            By.XPATH,
            "//button[normalize-space()='Yes' and ancestor::*[contains(normalize-space(), 'Do you want to continue') or contains(normalize-space(), 'Confirmation')]]",
        )
        if yes_buttons:
            self._set_status("IRCTC showed a confirmation popup, so the script is selecting Yes...")
            self._safe_click(yes_buttons[0])
            self.wait.until(
                lambda driver: not self._visible_elements(
                    By.XPATH,
                    "//button[normalize-space()='Yes' and ancestor::*[contains(normalize-space(), 'Do you want to continue') or contains(normalize-space(), 'Confirmation')]]",
                )
            )

    def _complete_passenger_and_payment_flow(self) -> None:
        self._wait_for_passenger_page()
        self._select_skip_card_benefits_if_present()
        self._fill_primary_passenger()
        self._select_bhim_upi_and_continue()
        self._set_status("Passenger details were filled and BHIM/UPI was selected in Brave. Complete the final IRCTC or UPI authorization manually.")

    def _wait_for_passenger_page(self) -> None:
        self._set_status("Waiting for the passenger details page...")
        try:
            self.wait.until(
                lambda driver: self._visible_elements(By.XPATH, "//input[contains(@placeholder, 'Name')]")
                and self._visible_elements(By.XPATH, "//input[contains(@placeholder, 'Age')]")
            )
        except TimeoutException as error:
            raise RuntimeError("IRCTC did not open the passenger details page after Book Now.") from error

    def _fill_primary_passenger(self) -> None:
        self._set_status("Filling passenger details...")
        name_input = self._first_visible_element(
            [(By.CSS_SELECTOR, "input[placeholder='Name']"), (By.XPATH, "//input[contains(@placeholder, 'Name')]")],
            "The passenger name field was not found on the current IRCTC page.",
        )
        age_input = self._first_visible_element(
            [(By.CSS_SELECTOR, "input[placeholder='Age']"), (By.XPATH, "//input[contains(@placeholder, 'Age')]")],
            "The passenger age field was not found on the current IRCTC page.",
        )

        self._replace_input_value(name_input, self.details.passenger.name)
        self._replace_input_value(age_input, self.details.passenger.age)

        try:
            passenger_row = name_input.find_element(By.XPATH, "./ancestor::*[.//input[contains(@placeholder, 'Age')]][1]")
        except Exception:
            passenger_row = self.browser

        dropdown_candidates = passenger_row.find_elements(By.CSS_SELECTOR, ".ui-dropdown")
        if not dropdown_candidates:
            dropdown_candidates = passenger_row.find_elements(By.CSS_SELECTOR, "[role='combobox']")

        visible_dropdowns = [dropdown for dropdown in dropdown_candidates if dropdown.is_displayed()]

        if visible_dropdowns:
            self._select_dropdown_option_from_element(visible_dropdowns[0], self._normalize_gender(self.details.passenger.gender))
        else:
            raise RuntimeError("The passenger gender selector was not found on the current IRCTC page.")

        if len(visible_dropdowns) >= 2:
            self._select_dropdown_option_from_element(visible_dropdowns[1], self.details.passenger.country)

        if len(visible_dropdowns) >= 3 and self.details.passenger.berth_preference:
            self._select_dropdown_option_from_element(visible_dropdowns[2], self._normalize_berth(self.details.passenger.berth_preference))

    def _select_skip_card_benefits_if_present(self) -> None:
        if self._select_radio_option_by_text("Skip", required=False):
            self._set_status("Selecting Skip for co-branded card benefits...")

    def _select_bhim_upi_and_continue(self) -> None:
        self._set_status("Selecting BHIM/UPI payment mode...")
        # Searching for specific text as per screenshot provided
        if not self._select_radio_option_by_text("Pay through BHIM/UPI", required=True):
            raise RuntimeError("The BHIM/UPI payment option was not found on the current IRCTC page.")

        continue_button = self._wait_for_clickable(By.XPATH, "//button[contains(normalize-space(), 'Continue')]")
        self._safe_click(continue_button)

    def _select_radio_option_by_text(self, option_text: str, required: bool) -> bool:
        candidates = self._visible_elements(By.XPATH, f"//*[contains(normalize-space(), '{option_text}')]")
        for candidate in candidates:
            click_targets: list[WebElement] = []
            for xpath in (
                "./ancestor-or-self::label[1]",
                "./ancestor-or-self::*[@role='radio'][1]",
                "./ancestor-or-self::*[contains(@class, 'ui-radiobutton')][1]",
                "./ancestor::*[.//input[@type='radio'] or .//*[contains(@class, 'ui-radiobutton-box')]][1]",
            ):
                for target in candidate.find_elements(By.XPATH, xpath):
                    if target.is_displayed():
                        click_targets.append(target)
            click_targets.append(candidate)

            for target in click_targets:
                try:
                    self._safe_click(target)
                    time.sleep(0.5)
                    return True
                except Exception:
                    continue

        if required:
            raise RuntimeError(f"The option '{option_text}' was not found on the current IRCTC page.")
        return False

    def _replace_input_value(self, element: WebElement, value: str) -> None:
        self._safe_click(element)
        element.send_keys(Keys.CONTROL, "a")
        element.send_keys(Keys.BACKSPACE)
        element.send_keys(value)
        time.sleep(0.2)

    def _select_dropdown_option_from_element(self, dropdown: WebElement, desired_value: str) -> None:
        clickable = dropdown
        if dropdown.tag_name.lower() == "p-dropdown":
            clickable = dropdown.find_element(By.CSS_SELECTOR, ".ui-dropdown")
        elif "ui-dropdown" not in (dropdown.get_attribute("class") or ""):
            nested_dropdowns = dropdown.find_elements(By.CSS_SELECTOR, ".ui-dropdown")
            if nested_dropdowns:
                clickable = nested_dropdowns[0]

        current_text = ""
        label_candidates = clickable.find_elements(By.CSS_SELECTOR, ".ui-dropdown-label")
        if label_candidates:
            current_text = " ".join(label_candidates[0].text.split())
            if current_text.upper() == desired_value.upper():
                return

        self._safe_click(clickable)
        self.wait.until(
            lambda driver: [
                element for element in self.browser.find_elements(
                    By.CSS_SELECTOR, "li[role='option'], .ui-dropdown-item, .ui-dropdown-items li"
                ) if element.is_displayed()
            ]
        )

        for option in self.browser.find_elements(By.CSS_SELECTOR, "li[role='option'], .ui-dropdown-item, .ui-dropdown-items li"):
            if not option.is_displayed():
                continue
            option_text = " ".join(option.text.split())
            if option_text.upper() == desired_value.upper() or desired_value.upper() in option_text.upper():
                self._safe_click(option)
                time.sleep(0.3)
                return

        raise RuntimeError(f"Could not find dropdown option '{desired_value}' on the current IRCTC page.")

    def _first_visible_element(self, candidates: list[tuple[By, str]], error_message: str) -> WebElement:
        for by, locator in candidates:
            elements = self._visible_elements(by, locator)
            if elements:
                return elements[0]
        raise RuntimeError(error_message)

    def _type_station(self, component_id: str, value: str) -> None:
        selector = f"p-autocomplete#{component_id} input[role='searchbox']"
        self._type_css(selector, value)
        time.sleep(1)
        field = self._wait_for_visible(By.CSS_SELECTOR, selector)
        field.send_keys(Keys.ARROW_DOWN)
        field.send_keys(Keys.ENTER)

    def _type_css(self, selector: str, value: str) -> None:
        element = self._wait_for_visible(By.CSS_SELECTOR, selector)
        self._replace_input_value(element, value)

    def _replace_text_css(self, selector: str, value: str) -> None:
        element = self._wait_for_visible(By.CSS_SELECTOR, selector)
        self._replace_input_value(element, value)

    def _select_dropdown_value(self, dropdown_id: str, desired_value: str) -> None:
        current_text = self._wait_for_visible(By.CSS_SELECTOR, f"p-dropdown#{dropdown_id} .ui-dropdown-label").text.strip()
        if current_text == desired_value:
            return

        dropdown = self._wait_for_clickable(By.CSS_SELECTOR, f"p-dropdown#{dropdown_id} .ui-dropdown")
        self._safe_click(dropdown)
        self.wait.until(
            lambda driver: [
                element for element in self.browser.find_elements(By.CSS_SELECTOR, "li[role='option'], .ui-dropdown-item")
                if element.is_displayed()
            ]
        )

        for option in self.browser.find_elements(By.CSS_SELECTOR, "li[role='option'], .ui-dropdown-item"):
            if not option.is_displayed():
                continue
            option_text = " ".join(option.text.split())
            if option_text.upper() == desired_value.upper():
                self._safe_click(option)
                return

        raise RuntimeError(f"Could not find dropdown option '{desired_value}'.")

    def _normalized_train_number(self) -> str:
        digits_only = re.sub(r"\D", "", self.details.train_no)
        if not digits_only:
            raise RuntimeError("Train No must contain digits.")
        return digits_only

    def _wait_until_submit_time_if_needed(self) -> None:
        if not self.details.submit_time:
            return

        try:
            target_clock = datetime.strptime(self.details.submit_time, "%H:%M:%S").time()
        except ValueError as error:
            raise RuntimeError("Submit Time must be in HH:MM:SS format.") from error

        now = datetime.now()
        target = datetime.combine(now.date(), target_clock)
        if target <= now:
            self._set_status("Submit time already passed today, so the search will be submitted immediately.")
            return

        self._set_status(f"Waiting to submit once at {target.strftime('%H:%M:%S')}...")

        while True:
            remaining = (target - datetime.now()).total_seconds()
            if remaining <= 0:
                break
            if remaining > 5:
                sleep_for = min(1.0, remaining - 4)
            else:
                sleep_for = SUBMIT_SPIN_SECONDS
            time.sleep(max(sleep_for, SUBMIT_SPIN_SECONDS))

    def _normalize_class(self, value: str) -> str:
        return CLASS_ALIASES.get(value.strip().upper(), value.strip())

    def _normalize_quota(self, value: str) -> str:
        return QUOTA_ALIASES.get(value.strip().upper(), value.strip().upper())

    def _normalize_gender(self, value: str) -> str:
        return GENDER_ALIASES.get(value.strip().upper(), value.strip().title())

    def _normalize_berth(self, value: str) -> str:
        return BERTH_ALIASES.get(value.strip().upper(), value.strip())

    def _wait_for_visible(self, by: By, locator: str) -> WebElement:
        self._switch_to_live_window()
        return self.wait.until(EC.visibility_of_element_located((by, locator)))

    def _wait_for_clickable(self, by: By, locator: str) -> WebElement:
        self._switch_to_live_window()
        return self.wait.until(EC.element_to_be_clickable((by, locator)))

    def _visible_elements(self, by: By, locator: str) -> list[WebElement]:
        return [element for element in self.browser.find_elements(by, locator) if element.is_displayed()]

    def _create_browser(self) -> webdriver.Chrome:
        brave_binary = self._find_brave_binary()
        BRAVE_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        options = Options()
        options.page_load_strategy = "eager"
        options.binary_location = str(brave_binary)
        options.add_argument("--start-maximized")
        options.add_argument("--disable-gpu")
        options.add_argument("--disable-notifications")
        options.add_argument("--disable-popup-blocking")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--remote-debugging-port=0")
        options.add_argument("--no-first-run")
        options.add_argument("--no-default-browser-check")
        options.add_argument(f"--user-data-dir={BRAVE_PROFILE_DIR}")
        options.add_argument("--blink-settings=imagesEnabled=false")
        options.add_experimental_option("detach", True)
        options.add_experimental_option("excludeSwitches", ["enable-logging"])
        options.add_experimental_option(
            "prefs",
            {
                "profile.managed_default_content_settings.images": 2,
                "credentials_enable_service": False,
                "profile.password_manager_enabled": False,
            },
        )
        return webdriver.Chrome(service=ChromeService(), options=options)

    def _find_brave_binary(self) -> Path:
        for path in BRAVE_CANDIDATE_PATHS:
            if path.exists():
                return path
        raise RuntimeError("Brave browser was not found on this computer.")

    def _switch_to_live_window(self) -> None:
        if self.browser is None:
            raise RuntimeError("Brave is not available.")

        handles = self.browser.window_handles
        if not handles:
            raise RuntimeError("Brave has no open windows left for Selenium to control.")

        if self.current_window_handle not in handles:
            self.current_window_handle = handles[-1]

        self.browser.switch_to.window(self.current_window_handle)

    def _friendly_webdriver_error(self, error: WebDriverException) -> str:
        message = str(error)
        lower_message = message.lower()
        if "target window already closed" in lower_message or "web view not found" in lower_message:
            return "Brave lost the active tab while the script was running."
        if "devtoolsactiveport" in lower_message or "failed to start" in lower_message:
            return "Brave started and then crashed before Selenium could attach to it."
        return f"Selenium could not control Brave: {message}"

    def _set_status(self, message: str) -> None:
        self.status_callback(message)

class IRCTCBookingApp(ttk.Frame):
    OPTIONAL_FIELDS = {"submit_time", "berth_preference"}
    FIELD_DEFINITIONS = [
        ("User ID", "user_id", False),
        ("Password", "password", True),
        ("Train No", "train_no", False),
        ("From Station", "from_station", False),
        ("To Station", "to_station", False),
        ("Journey Date (DD/MM/YYYY)", "journey_date", False),
        ("Class", "travel_class", False),
        ("Quota", "quota", False),
        ("Passenger Name", "passenger_name", False),
        ("Passenger Age", "passenger_age", False),
        ("Passenger Gender (Male/Female/Transgender)", "passenger_gender", False),
        ("Berth Preference (optional)", "berth_preference", False),
        ("Submit Time (HH:MM:SS, optional)", "submit_time", False),
    ]

    def __init__(self, master: Tk) -> None:
        super().__init__(master, padding=16)
        self.master = master
        self.entries: dict[str, ttk.Entry] = {}
        self.status_var = StringVar(value="Ready")
        self.submit_button: ttk.Button | None = None
        self._build_form()

    def _build_form(self) -> None:
        self.master.title("IRCTC Booking Assistant - Brave")
        self.master.resizable(False, False)

        ttk.Label(self, text="Current IRCTC Brave Flow", font=("Segoe UI", 11, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8)
        )

        for row_index, (label_text, key, is_password) in enumerate(self.FIELD_DEFINITIONS, start=1):
            ttk.Label(self, text=label_text).grid(row=row_index, column=0, sticky="w", pady=4, padx=(0, 8))
            entry = ttk.Entry(self, width=34, show="*" if is_password else "")
            entry.grid(row=row_index, column=1, sticky="ew", pady=4)
            self.entries[key] = entry

        self.submit_button = ttk.Button(self, text="Start Booking in Brave", command=self._start_booking)
        self.submit_button.grid(row=len(self.FIELD_DEFINITIONS) + 1, column=0, columnspan=2, sticky="ew", pady=(16, 8))

        ttk.Label(self, textvariable=self.status_var, foreground="#1f4e79", wraplength=420).grid(
            row=len(self.FIELD_DEFINITIONS) + 2, column=0, columnspan=2, sticky="w"
        )

        self.columnconfigure(1, weight=1)

    def _start_booking(self) -> None:
        try:
            details = self._collect_details()
        except ValueError as error:
            messagebox.showerror("Invalid input", str(error), parent=self.master)
            return

        messagebox.showinfo(
            "Before you continue",
            "Brave will open next. The script will fill your credentials and press SIGN IN automatically. "
            "If IRCTC shows captcha or OTP after that, complete only that challenge manually in Brave. "
            "The script will then search trains, open the requested train, fill the first passenger row, "
            "and choose BHIM/UPI before moving to the next IRCTC step. If Submit Time is filled, it will "
            "send one timed submit at that exact time.",
            parent=self.master,
        )

        self._set_status("Starting Brave automation...")
        self.submit_button.config(state="disabled")
        Thread(target=self._run_booking, args=(details,), daemon=True).start()

    def _run_booking(self, details: BookingDetails) -> None:
        try:
            IRCTCBraveAutomation(details, self._thread_safe_status).run()
        except Exception as error: 
            self.master.after(0, self._finish_booking, False, str(error))
        else:
            self.master.after(
                0,
                self._finish_booking,
                True,
                "Brave filled the passenger row and selected BHIM/UPI. Complete any final IRCTC or UPI authorization manually.",
            )

    def _finish_booking(self, success: bool, message: str) -> None:
        self.submit_button.config(state="normal")
        self._set_status(message)
        if not success:
            messagebox.showerror("IRCTC Booking Assistant - Brave", message, parent=self.master)

    def _collect_details(self) -> BookingDetails:
        values = {key: entry.get().strip() for key, entry in self.entries.items()}
        for key, value in values.items():
            if key in self.OPTIONAL_FIELDS:
                continue
            if not value:
                raise ValueError(f"{key.replace('_', ' ').title()} is required.")

        try:
            datetime.strptime(values["journey_date"], "%d/%m/%Y")
        except ValueError as error:
            raise ValueError("Journey Date must be in DD/MM/YYYY format.") from error

        submit_time = values["submit_time"] or None
        if submit_time:
            try:
                datetime.strptime(submit_time, "%H:%M:%S")
            except ValueError as error:
                raise ValueError("Submit Time must be in HH:MM:SS format.") from error

        if not values["passenger_age"].isdigit():
            raise ValueError("Passenger Age must be a number.")

        normalized_gender = GENDER_ALIASES.get(values["passenger_gender"].upper())
        if not normalized_gender:
            raise ValueError("Passenger Gender must be Male, Female, or Transgender.")

        return BookingDetails(
            user_id=values["user_id"],
            password=values["password"],
            train_no=values["train_no"],
            from_station=values["from_station"],
            to_station=values["to_station"],
            journey_date=values["journey_date"],
            travel_class=values["travel_class"],
            quota=values["quota"],
            passenger=PassengerDetails(
                name=values["passenger_name"],
                age=values["passenger_age"],
                gender=normalized_gender,
                berth_preference=values["berth_preference"] or "No Preference",
            ),
            submit_time=submit_time,
        )

    def _set_status(self, message: str) -> None:
        self.status_var.set(message)

    def _thread_safe_status(self, message: str) -> None:
        self.master.after(0, self._set_status, message)

def main() -> None:
    root = Tk()
    app = IRCTCBookingApp(root)
    app.pack(fill="both", expand=True)
    root.mainloop()

if __name__ == "__main__":
    main()