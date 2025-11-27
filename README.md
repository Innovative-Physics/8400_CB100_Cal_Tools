# CB100 Calibration Tools

A Python-based application for interacting with CB100 devices via Bluetooth Low Energy (BLE). This tool provides a Graphical User Interface (GUI) for device scanning, connection, real-time temperature monitoring, data acquisition, and dose calibration.

## Features

*   **BLE Device Management**: Scan for and connect to `CB100-` devices.
*   **Real-time Monitoring**: View Ambient and MCU temperatures from connected devices.
*   **Data Acquisition**:
    *   Start and stop data capture.
    *   Save captured data to CSV files.
    *   Load and manage existing CSV datasets.
*   **Calibration**:
    *   Perform dose scaling optimization.
    *   Generate polynomial fits for Dose vs. Charge curves.
    *   Visualize calibration results with interactive plots.
    *   Save calibration parameters to JSON.

## Prerequisites

*   **Python 3.8+**
*   **Operating System**: Windows (recommended for BLE support), macOS, or Linux.

## Installation

1.  **Clone the repository** (or download the source code):
    ```bash
    git clone <repository-url>
    cd 8400_CB100_Cal_Tools
    ```

2.  **Create a virtual environment** (optional but recommended):
    ```bash
    python -m venv venv
    # Windows
    venv\Scripts\activate
    # macOS/Linux
    source venv/bin/activate
    ```

3.  **Install dependencies**:
    You can install the required packages using `pip`.
    ```bash
    pip install PyQt6 bleak pandas numpy scipy matplotlib
    ```

## Usage

### Running the GUI

To start the main application:

```bash
python ble_qt_gui.py
```

1.  **Acquisition Tab**:
    *   Click **Scan** to find nearby CB100 devices.
    *   Select a device from the list and click **Connect**.
    *   Monitor temperatures in the table.
    *   Use **Start Capture** / **Stop Capture** to record data.
    *   Click **Save CSV** to export the recorded data.

2.  **Calibration Tab**:
    *   Use **Load CSV** to import dose data.
    *   Click **Run Calibration** to perform the analysis (invokes `calibration_core.py`).
    *   View the generated plots and logs.

### Running Calibration Standalone

You can also run the calibration logic directly from the command line:

```bash
python calibration_core.py --datafile <path_to_csv>
```

This will process the specified CSV file, generate plots, and save fit parameters to a JSON file.

## Project Structure

*   `ble_qt_gui.py`: The main entry point for the GUI application. Handles UI interactions and connects the BLE manager with the UI.
*   `ble_qt_manager.py`: Manages BLE operations (scanning, connecting, reading characteristics) using the `bleak` library. Runs in a separate thread/event loop.
*   `calibration_core.py`: Contains the core logic for data processing, polynomial fitting, and plotting.
*   `main_window.ui`: The Qt Designer UI file defining the layout of the application.

## Troubleshooting

*   **BLE Connection Issues**: Ensure your Bluetooth adapter is enabled. If a device fails to connect, try restarting the application or the device.
*   **Missing Dependencies**: If you encounter `ModuleNotFoundError`, ensure you have installed all requirements listed in the Installation section.

## License

[Insert License Information Here]
