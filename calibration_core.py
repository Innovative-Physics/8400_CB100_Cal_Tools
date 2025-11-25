import argparse
import logging
import pickle as pkl
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple, Union
from dataclasses import dataclass
import matplotlib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.interpolate import PchipInterpolator
from scipy.optimize import root_scalar
from scipy.optimize import NonlinearConstraint, minimize
import json

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('dose_scaling.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)



POLY_CONFIG = {
    'max_degree': 5,  # Maximum polynomial degree for fitting dose vs charge curves
    'default_degree': 3,  # Default polynomial degree for function parameters
    'extrapolation_degree': 6  # Degree used for extrapolation in main function
}

@dataclass
class DosimeterData:
    """Data class to hold dosimeter measurement data."""
    data: pd.DataFrame
    filename: str = ""

    @classmethod
    def from_csv(cls, filepath: str) -> 'DosimeterData':
        """Create DosimeterData instance from CSV file.
        
        Args:
            filepath: Path to the CSV file containing dosimeter data
            
        Returns:
            DosimeterData instance with data loaded from CSV
        """
        data = pd.read_csv(filepath)
        filename = Path(filepath).stem

        return cls(data=data, filename=filename)

    def add_filename(self, filename: str) -> None:
        """Add or update the filename attribute.
        
        Args:
            filename: Name of the file (with or without extension)
        """
        self.filename = Path(filename).stem


def find_charge_for_dose(dose_charge_interp, target_dose, charge_range, search_range=None):
    """
    Find the charge value that corresponds to a target dose using root finding.
    Supports extrapolation beyond the measured data range.
    
    Args:
        dose_charge_interp: PchipInterpolator object
        target_dose: Target dose value in mSv
        charge_range: Tuple of (min_charge, max_charge) for measured data range
        search_range: Optional tuple of (min_search, max_search) for root finding.
                     If None, will use charge_range or auto-extend for extrapolation.
    """
    def objective(charge):
        return dose_charge_interp(charge) - target_dose

    # Check if target dose is within reasonable bounds
    min_dose = dose_charge_interp(charge_range[0])
    max_dose = dose_charge_interp(charge_range[1])

    if target_dose < min_dose or target_dose > max_dose:
        logger.warning(
            f"Target dose {target_dose} mSv/h is outside measured range [{min_dose:.1f}, {max_dose:.1f}] mSv/h")

    try:
        result = root_scalar(objective, bracket=charge_range, method='brentq')
        if result.converged:
            return result.root
        else:
            return None
    except ValueError:
        # If brentq fails, try with a wider range
        try:
            # Use a much wider range for extrapolation
            if target_dose < min_dose:
                wide_range = (charge_range[0] * 0.1, charge_range[1])
            else:
                wide_range = (charge_range[0], charge_range[1] * 1.5)

            result = root_scalar(
                objective, bracket=wide_range, method='brentq')
            if result.converged:
                return result.root
        except ValueError:
            pass
        return None


def find_charge_for_dose_polynomial(fit_func, target_dose, search_range=None):
    """
    Find charge for target dose using polynomial fit.
    More stable for extrapolation than PCHIP.
    """
    def objective(charge):
        return fit_func(charge) - target_dose

    if search_range is None:
        # Use a reasonable range based on your data
        search_range = (0, 1000)  # Adjust based on your charge range

    try:
        result = root_scalar(objective, bracket=search_range, method='brentq')
        if result.converged:
            return result.root
        else:
            return None
    except ValueError:
        return None


def fit_poly_min_rel_err(charge_data, dose_data, max_degree=None, use_robust_fitting=True, use_weighted_fitting=True):
    """
    Fit polynomial by minimizing relative error with improved objective functions.
    
    Args:
        charge_data: Array of charge values
        dose_data: Array of dose values
        max_degree: Maximum polynomial degree to try (if None, uses POLY_CONFIG['max_degree'])
        use_robust_fitting: Whether to use robust fitting (Huber loss)
        use_weighted_fitting: Whether to use weighted fitting based on dose magnitude
        
    Returns:
        best_poly_func: Best polynomial function
        best_degree: Degree of best polynomial
        best_r2: R-squared of best fit
        best_coeffs: Coefficients of best polynomial
    """
    # Use global config if max_degree is not specified
    if max_degree is None:
        max_degree = POLY_CONFIG['max_degree']
    
    def relative_error_objective_basic(coeffs, x, y):
        """Basic relative error objective function."""
        poly_func = np.poly1d(coeffs)
        y_pred = poly_func(x)
        # Relative error: (y_true - y_pred) / y_true
        relative_errors = (y - y_pred) / y
        # Return sum of squared relative errors
        return np.sum(relative_errors**2)
    
    def relative_error_objective_robust(coeffs, x, y, delta=0.1):
        """Robust relative error objective using Huber loss."""
        poly_func = np.poly1d(coeffs)
        y_pred = poly_func(x)
        relative_errors = (y - y_pred) / y
        
        # Huber loss for robustness against outliers
        abs_errors = np.abs(relative_errors)
        huber_loss = np.where(abs_errors <= delta, 
                             0.5 * relative_errors**2,
                             delta * abs_errors - 0.5 * delta**2)
        return np.sum(huber_loss)
    
    def relative_error_objective_weighted(coeffs, x, y):
        """Weighted relative error objective based on dose magnitude."""
        poly_func = np.poly1d(coeffs)
        y_pred = poly_func(x)
        relative_errors = (y - y_pred) / y
        
        # Weight by dose magnitude - higher doses get more weight
        weights = y / np.mean(y)  # Normalize weights
        return np.sum(weights * relative_errors**2)
    
    def relative_error_objective_combined(coeffs, x, y, delta=0.1):
        """Combined objective: robust + weighted + regularization."""
        poly_func = np.poly1d(coeffs)
        y_pred = poly_func(x)
        relative_errors = (y - y_pred) / y
        
        # Robust Huber loss
        abs_errors = np.abs(relative_errors)
        huber_loss = np.where(abs_errors <= delta, 
                             0.5 * relative_errors**2,
                             delta * abs_errors - 0.5 * delta**2)
        
        # Weight by dose magnitude
        weights = y / np.mean(y)
        weighted_loss = np.sum(weights * huber_loss)
        
        # Add regularization to prevent overfitting
        # Penalize large coefficients (L2 regularization)
        regularization = 0.001 * np.sum(coeffs**2)
        
        return weighted_loss + regularization
    
    # Choose objective function based on parameters
    if use_robust_fitting and use_weighted_fitting:
        objective_func = relative_error_objective_combined
        logger.info("Using combined robust + weighted + regularized objective")
    elif use_robust_fitting:
        objective_func = relative_error_objective_robust
        logger.info("Using robust (Huber) objective")
    elif use_weighted_fitting:
        objective_func = relative_error_objective_weighted
        logger.info("Using weighted objective")
    else:
        objective_func = relative_error_objective_basic
        logger.info("Using basic relative error objective")

    best_degree = 1
    best_r2 = float('inf')  # Lower is better for error
    best_coeffs = None
    best_poly_func = None
    best_relative_error = float('inf')

    for degree in range(2, max_degree + 1):
        # Try multiple initial guesses for better optimization
        initial_guesses = []
        
        # Standard polyfit
        try:
            initial_guesses.append(np.polyfit(charge_data, dose_data, degree))
        except:
            pass
        
        # Log-space polyfit (better for relative errors)
        try:
            log_dose = np.log(dose_data + 1e-10)  # Add small constant to avoid log(0)
            log_coeffs = np.polyfit(charge_data, log_dose, degree)
            # Convert back to linear space for initial guess
            initial_guesses.append(log_coeffs)
        except:
            pass
        
        # Weighted polyfit
        try:
            weights = dose_data / np.mean(dose_data)
            weighted_coeffs = np.polyfit(charge_data, dose_data, degree, w=weights)
            initial_guesses.append(weighted_coeffs)
        except:
            pass
        
        if not initial_guesses:
            logger.warning(f"No valid initial guesses for degree {degree}")
            continue

        best_result_for_degree = None
        best_error_for_degree = float('inf')

        for i, initial_coeffs in enumerate(initial_guesses):
            try:
                # Minimize relative error with different optimization methods
                methods = ['Nelder-Mead', 'Powell', 'CG']
                
                for method in methods:
                    try:
                        result = minimize(
                            objective_func,
                            initial_coeffs,
                            args=(charge_data, dose_data),
                            method=method,
                            options={'maxiter': 10000}
                        )
                        
                        if result.success:
                            # Evaluate the fit
                            poly_func = np.poly1d(result.x)
                            dose_pred = poly_func(charge_data)
                            
                            # Calculate relative error
                            relative_errors = (dose_data - dose_pred) / dose_data
                            total_relative_error = np.sum(relative_errors**2)
                            
                            # Calculate R-squared
                            ss_res = np.sum((dose_data - dose_pred) ** 2)
                            ss_tot = np.sum((dose_data - np.mean(dose_data)) ** 2)
                            r2 = 1 - (ss_res / ss_tot)
                            
                            if total_relative_error < best_error_for_degree:
                                best_error_for_degree = total_relative_error
                                best_result_for_degree = (result.x, r2, poly_func)
                                
                    except Exception as e:
                        logger.debug(f"Method {method} failed for degree {degree}, guess {i}: {e}")
                        continue
                        
            except Exception as e:
                logger.debug(f"Initial guess {i} failed for degree {degree}: {e}")
                continue

        if best_result_for_degree is not None:
            coeffs, r2, poly_func = best_result_for_degree
            
            logger.info(
                f"Degree {degree}: Relative error = {best_error_for_degree:.6f}, R² = {r2:.6f}")

            if best_error_for_degree < best_relative_error:
                best_relative_error = best_error_for_degree
                best_r2 = r2
                best_degree = degree
                best_coeffs = coeffs
                best_poly_func = poly_func
        else:
            logger.warning(f"All optimization attempts failed for degree {degree}")

    return best_poly_func, best_degree, best_r2, best_coeffs


def compare_objective_functions(charge_data, dose_data, max_degree=None):
    """
    Compare different objective functions to find the best one for the data.
    
    Args:
        charge_data: Array of charge values
        dose_data: Array of dose values
        max_degree: Maximum polynomial degree to try (if None, uses POLY_CONFIG['max_degree'])
        
    Returns:
        best_config: Dictionary with best configuration
        all_results: Dictionary with all results for comparison
    """
    if max_degree is None:
        max_degree = POLY_CONFIG['max_degree']
    logger.info("Comparing different objective functions...")
    
    configurations = [
        {'name': 'Basic', 'robust': False, 'weighted': False},
        {'name': 'Robust', 'robust': True, 'weighted': False},
        {'name': 'Weighted', 'robust': False, 'weighted': True},
        {'name': 'Combined', 'robust': True, 'weighted': True},
    ]
    
    all_results = {}
    best_config = None
    best_error = float('inf')
    
    for config in configurations:
        logger.info(f"Testing {config['name']} configuration...")
        
        try:
            poly_func, degree, r2, coeffs = fit_poly_min_rel_err(
                charge_data, dose_data, max_degree,
                use_robust_fitting=config['robust'],
                use_weighted_fitting=config['weighted']
            )
            
            if poly_func is not None:
                dose_pred = poly_func(charge_data)
                relative_errors = (dose_data - dose_pred) / dose_data
                total_relative_error = np.sum(relative_errors**2)
                
                mean_abs_error = np.mean(np.abs(relative_errors))
                max_abs_error = np.max(np.abs(relative_errors))
                
                result = {
                    'poly_func': poly_func,
                    'degree': degree,
                    'r2': r2,
                    'coeffs': coeffs,
                    'total_relative_error': total_relative_error,
                    'mean_abs_error': mean_abs_error,
                    'max_abs_error': max_abs_error,
                    'config': config
                }
                
                all_results[config['name']] = result
                
                logger.info(f"  {config['name']}: Error={total_relative_error:.6f}, "
                          f"Mean={mean_abs_error:.4f}, Max={max_abs_error:.4f}, R²={r2:.6f}")
                
                if total_relative_error < best_error:
                    best_error = total_relative_error
                    best_config = result
                    
        except Exception as e:
            logger.warning(f"Configuration {config['name']} failed: {e}")
            continue
    
    if best_config:
        logger.info(f"Best configuration: {best_config['config']['name']}")
        logger.info(f"Best relative error: {best_config['total_relative_error']:.6f}")
    
    return best_config, all_results


def init_fit(dose_data: DosimeterData) -> None:
    """Main function to run the dose scaling optimisation."""
    logger.info(f"Process ing datafile: {dose_data.filename}")

    data = dose_data.data
    grouped_data = data.groupby('N')

    unique_N_values = sorted(data['N'].unique())
    logger.info(
        f"Found {len(unique_N_values)} unique energy groups: {unique_N_values}")

    results = {}

    for N_val in unique_N_values:
        if N_val != 80:
            continue

        group = grouped_data.get_group(N_val)
        logger.info(
            f"Processing energy group N = {N_val} with {len(group)} data points")

        dose_mSv = np.array(group['Dose_Sv'].values * 1000)
        avg_charge = np.array(group['AvgCharge'].values)
        sort_indices = np.argsort(avg_charge)
        avg_charge_sorted = avg_charge[sort_indices]
        dose_mSv_sorted = dose_mSv[sort_indices]

        unique_mask = np.concatenate(([True], np.diff(avg_charge_sorted) != 0))
        avg_charge_unique = avg_charge_sorted[unique_mask]
        dose_mSv_unique = dose_mSv_sorted[unique_mask]

        dose_charge_interp = PchipInterpolator(
            avg_charge_unique, dose_mSv_unique, extrapolate=True)

        charge_fine = np.linspace(
            avg_charge_unique.min(), avg_charge_unique.max(), 1000)
        dose_pchip = dose_charge_interp(charge_fine)

        logger.info(f"Comparing objective functions for N={N_val}...")
        best_config, all_results = compare_objective_functions(
            avg_charge_unique, dose_mSv_unique, max_degree=POLY_CONFIG['extrapolation_degree']
        )
        
        if best_config:
            fit_func = best_config['poly_func']
            fit_degree = best_config['degree']
            fit_r2 = best_config['r2']
            fit_coeffs = best_config['coeffs']
            fit_method = best_config['config']['name']
            fit_relative_error = best_config['total_relative_error']
        else:
            fit_func, fit_degree, fit_r2, fit_coeffs = fit_poly_min_rel_err(
                avg_charge_unique, dose_mSv_unique, max_degree=POLY_CONFIG['extrapolation_degree']
            )
            fit_method = "Basic"
            fit_relative_error = float('inf')

        results[N_val] = {
            'avg_charge': avg_charge_unique,
            'dose_mSv': dose_mSv_unique,
            'charge_fine': charge_fine,
            'dose_fine': dose_pchip,
            'fit_degree': fit_degree,
            'fit_coeffs': fit_coeffs,
            'fit_r2': fit_r2,
            'fit_method': fit_method,
            'fit_relative_error': fit_relative_error,
            'fit_func': fit_func
        }

    plt.figure(figsize=(12, 8))
    colors = plt.cm.viridis(np.linspace(0, 1, len(unique_N_values)))
    for i, N_val in enumerate(unique_N_values):
        if N_val != 80:
            continue
        result = results[N_val]

        plt.scatter(result['avg_charge'], result['dose_mSv'], color=colors[i],
                    label=f'N = {N_val}', s=50, alpha=0.7)

        plt.plot(result['charge_fine'], result['fit_func'](result['charge_fine']),
                 color='black', label=f'{result["fit_method"]} Fit', linewidth=2, alpha=0.7)

        plt.plot(result['charge_fine'], result['dose_fine'],
                 color='red', label=f'Pchip Interpolation', linewidth=2, alpha=0.7)

    plt.xlabel("Average Charge")
    plt.ylabel("Dose (mSv)")
    plt.title(f"Dose vs Charge by Energy Setting - {dose_data.filename}")
    plt.legend()
    plt.grid(True, alpha=0.3)
    plt.show()

    plt.figure(figsize=(12, 8))
    colors = plt.cm.viridis(np.linspace(0, 1, len(unique_N_values)))

    for i, N_val in enumerate(unique_N_values):
        if N_val != 80:
            continue
        result = results[N_val]
        charge_fine = result['charge_fine']
        dose_pchip = result['dose_fine']
        fit_func = result['fit_func']

        # Plot original data points
        plt.scatter(result['avg_charge'], result['dose_mSv'], color=colors[i],
                    label=f'N = {N_val} (data)', s=50, alpha=0.7)

        # Plot fitted function
        charge_fine = np.linspace(
            result['avg_charge'].min(), result['avg_charge'].max()*1.5, 1000)
        dose_fitted = fit_func(charge_fine)
        plt.plot(charge_fine, dose_fitted, color=colors[i],
                 label=f'N = {N_val} ({result["fit_method"]}, deg={result["fit_degree"]})',
                 linewidth=2, alpha=0.8)
        logger.info(f"N = {N_val}: {result['fit_method']} (R²={result['fit_r2']:.4f}, Error={result['fit_relative_error']:.6f})")

    plt.xlabel("Average Charge")
    plt.ylabel("Dose (mSv)")
    plt.title(f"Improved Fits to Dose vs Charge - {dose_data.filename}")
    plt.legend()
    plt.grid(True, alpha=0.3)
    plt.show()

    plt.figure(figsize=(12, 8))

    for i, N_val in enumerate(unique_N_values):
        if N_val != 80:
            continue
        result = results[N_val]
        avg_charge = result['avg_charge']
        dose_mSv = result['dose_mSv']
        fit_func = result['fit_func']

        dose_pred = fit_func(avg_charge)

        percentage_error = ((dose_mSv - dose_pred) / dose_mSv) * 100

        plt.scatter(avg_charge, percentage_error, color=colors[i],
                    label=f'N = {N_val}', s=50, alpha=0.7)

        plt.axhline(y=0, color='black', linestyle='--', alpha=0.5)

        logger.info(
            f"N = {N_val}: Mean percentage error = {np.mean(percentage_error):.2f}%")
        logger.info(
            f"N = {N_val}: Max percentage error = {np.max(np.abs(percentage_error)):.2f}%")

    plt.xlabel("Average Charge")
    plt.ylabel("Percentage Error (%)")
    plt.title(f"Percentage Error vs Charge - {dose_data.filename}")
    plt.legend()
    plt.grid(True, alpha=0.3)
    plt.show()

    return results


def main(dose_data: DosimeterData) -> None:
    results = init_fit(dose_data)

    N_80_result = results[80]


    fit_degree = N_80_result['fit_degree']
    fit_coeffs = N_80_result['fit_coeffs']
    fit_r2 = N_80_result['fit_r2']
    fit_func = N_80_result['fit_func']

    fit_params = {
        'N_value': 80,
        'fit_degree': fit_degree,
        'coefficients': fit_coeffs.tolist(),
        'r2_score': fit_r2,
        'avg_charge_range': {
            'min': float(N_80_result['avg_charge'].min()),
            'max': float(N_80_result['avg_charge'].max())
        },
        'dose_range': {
            'min': float(N_80_result['dose_mSv'].min()),
            'max': float(N_80_result['dose_mSv'].max())
        }
    }

    logger.info(f"Selected fit parameters for N=80:")
    logger.info(f"  Fit degree: {fit_degree}")
    logger.info(f"  R² value: {fit_r2:.4f}")
    logger.info(f"  Coefficients: {fit_coeffs}")

    with open(f'{dose_data.filename}_fit_params.json', 'w') as f:
        json.dump(fit_params, f, indent=2)

    logger.info(
        f"Saved fit parameters to {dose_data.filename}_fit_params.json")
    logger.info(f"Fit degree: {fit_degree}")
    logger.info(f"R² value: {fit_r2:.4f}")
    logger.info(f"Polynomial coefficients: {fit_coeffs}")


if __name__ == '__main__':

    parser = argparse.ArgumentParser(
        description='Scale dose curves to match target doses.')
    parser.add_argument('--datafile', type=str, default='CB100-002_summary.csv',
                        help='Name of the datafile to process')
    args = parser.parse_args()

    data = DosimeterData.from_csv(args.datafile)
    logger.info(f"Loaded datafile: {data.filename}")
    main(data)


