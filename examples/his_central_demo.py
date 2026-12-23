#!/usr/bin/env python3
"""
HIS-Central demo (command line version of dab-py_demo_his_central.ipynb, steps 2.1-2.6.3).

Discovers and accesses HIS-Central data through the DAB O&M API:
  2.2   authenticate (HIS-Central account login, or personal token)
  2.2.1 list the available properties and the countries
  2.3   define the constraints (bounding box, observed property, ontology)
  2.4   get the features (stations), optionally the next page
  2.5   get the observations, for all the features and for one feature
  2.6   get the data points of one observation, show them and plot them

Authentication:
  * HIS-Central account (default): a link is printed; open it in a browser,
    log in and approve. Use --token-file to keep the login between runs, and
    --offline for a login that lasts (Keycloak removes it after a period without use).
    With --no-interactive (scheduled runs) the script never asks to log in: if the
    saved login is missing or no longer valid it exits at once with exit code 2.
  * personal token: set the HIS_CENTRAL_TOKEN environment variable
    (not passed on the command line, so it does not end up in the shell history).

Examples:
  python his_central_demo.py
  python his_central_demo.py --token-file ~/.dabpy/his-central-tokens.json
  HIS_CENTRAL_TOKEN=... python his_central_demo.py --next-page --save-plot plot.png
  # scheduled runs (cron): log in once by hand with --offline, then
  python his_central_demo.py --token-file ~/.dabpy/his-central-tokens.json --no-interactive --no-plot
  python his_central_demo.py --bbox 41.777 12.392 41.832 12.456 --observed-property "" --ontology ""
"""

import argparse
import os
import sys

import pandas as pd

from dabpy import HISCentralClient, Constraints, AuthenticationError


def show(title, df, max_rows):
    print(f"\n--- {title} ---")
    if df is None or df.empty:
        print("(no results)")
    else:
        print(df.to_string(max_rows=max_rows))


def pick(items, index, what):
    """items[index], or the last item (with a warning) if the index is out of range."""
    if len(items) == 0:
        return None
    if index >= len(items):
        print(f"Warning: only {len(items)} {what} available, using the last one (index {len(items) - 1}).")
        index = len(items) - 1
    return items[index]


def parse_args():
    p = argparse.ArgumentParser(
        description="HIS-Central demo: properties, features, observations and data points.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    auth = p.add_argument_group("authentication")
    auth.add_argument("--token-file", default=None,
                      help="file where the account login tokens are kept between runs "
                           "(contains credentials: keep it private); default: not saved")
    auth.add_argument("--offline", action="store_true",
                      help="request a long lived refresh token (offline_access scope)")
    auth.add_argument("--open-browser", action="store_true",
                      help="open the login link in the browser automatically")
    auth.add_argument("--no-interactive", action="store_true",
                      help="for scheduled runs: use only the login saved in --token-file and exit "
                           "with code 2 if it is missing or no longer valid, instead of asking to log in")

    q = p.add_argument_group("constraints (step 2.3)")
    q.add_argument("--bbox", nargs=4, type=float, metavar=("SOUTH", "WEST", "NORTH", "EAST"),
                   default=(42.425, 9.844, 43.981, 11.625), help="bounding box (default: Tuscany)")
    q.add_argument("--observed-property", default="livello",
                   help='observed property; "" for none')
    q.add_argument("--ontology", default="his-central",
                   help='ontology to expand the observed property (whos or his-central); "" for none')
    q.add_argument("--country", help="country code (ISO3)")
    q.add_argument("--provider", help="data provider identifier")
    q.add_argument("--limit", type=int, help="maximum number of records per page")

    s = p.add_argument_group("steps")
    s.add_argument("--skip-properties", action="store_true", help="skip step 2.2.1")
    s.add_argument("--next-page", action="store_true", help="also fetch the next page of features (step 2.4.2)")
    s.add_argument("--feature-index", type=int, default=7,
                   help="feature (station) whose observations are retrieved (step 2.5.2)")
    s.add_argument("--observation-index", type=int, default=1,
                   help="observation whose data points are retrieved (step 2.6)")
    s.add_argument("--begin", default="2025-01-01T00:00:00Z", help="data points begin time")
    s.add_argument("--end", default="2025-02-01T00:00:00Z", help="data points end time")

    o = p.add_argument_group("output")
    o.add_argument("--max-rows", type=int, default=20, help="maximum table rows printed")
    o.add_argument("--csv", metavar="FILE", help="also save the data points to a CSV file")
    plot = o.add_mutually_exclusive_group()
    plot.add_argument("--save-plot", metavar="FILE", help="save the plot to an image file instead of showing it")
    plot.add_argument("--no-plot", action="store_true", help="do not plot the time series")
    return p.parse_args()


def main():
    args = parse_args()
    if args.no_interactive and not args.token_file and not os.environ.get("HIS_CENTRAL_TOKEN"):
        print("--no-interactive needs --token-file (or HIS_CENTRAL_TOKEN).", file=sys.stderr)
        return 2

    # 2.2: Initialize the HIS-Central client (authentication & view)
    token = os.environ.get("HIS_CENTRAL_TOKEN")
    if token:
        print("Using the personal token from HIS_CENTRAL_TOKEN.")
        client = HISCentralClient(token=token, view="his-central")
    else:
        client = HISCentralClient(view="his-central", token_file=args.token_file)
        scope = "openid offline_access" if args.offline else "openid"
        client.login(scope=scope, open_browser=args.open_browser, interactive=not args.no_interactive)

    # 2.2.1: Explore the available properties
    if not args.skip_properties:
        properties = client.get_properties()
        show("Available properties", properties.to_df(), args.max_rows)
        countries = client.get_properties("country")
        show("Countries", countries.to_df(), args.max_rows)

    # 2.3: Define the constraints
    constraints = Constraints(
        bbox=tuple(args.bbox),
        observedProperty=args.observed_property or None,
        ontology=args.ontology or None,
        country=args.country,
        provider=args.provider,
        limit=args.limit,
    )

    # 2.4: Get the features
    features = client.get_features(constraints)
    show("Features (page 1)", features.to_df(), args.max_rows)
    if args.next_page:
        features.next()
        show(f"Features (page {features.page})", features.to_df(), args.max_rows)
    if len(features) == 0:
        print("No features found: try different constraints.")
        return 0

    # 2.5.1: Get the observations (same constraints)
    observations = client.get_observations(constraints)
    show("Observations", observations.to_df(), args.max_rows)

    # 2.5.2: Get the observations of one feature (station)
    feature = pick(features, args.feature_index, "features")
    print(f"\nSelected feature: {feature.id} ({feature.name})")
    feature_observations = client.get_observations(Constraints(feature=feature.id))
    show(f"Observations of {feature.name}", feature_observations.to_df(), args.max_rows)
    if len(feature_observations) == 0:
        print("No observations for this feature.")
        return 0

    # 2.6.1: Get one observation with its data points
    observation = pick(feature_observations, args.observation_index, "observations")
    print(f"\nSelected observation: {observation.id} ({observation.observed_property})")
    obs_with_data = client.get_observation_with_data(observation.id, begin=args.begin, end=args.end)

    # 2.6.2: Data points as a table
    points = client.points_to_df(obs_with_data)
    show("Data points", points, args.max_rows)
    if args.csv and not points.empty:
        points.to_csv(args.csv, index=False)
        print(f"Data points saved to {args.csv}")

    # 2.6.3: Time series plot
    if obs_with_data and obs_with_data.points and not args.no_plot:
        import matplotlib
        if args.save_plot:
            matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        if args.save_plot:
            plt.show = lambda *a, **k: plt.savefig(args.save_plot)
        title = f"{feature.name} - {obs_with_data.observed_property}"
        client.plot_observation(obs_with_data, title)
        if args.save_plot:
            print(f"Plot saved to {args.save_plot}")
    return 0


if __name__ == "__main__":
    pd.set_option("display.width", 200)
    try:
        sys.exit(main())
    except AuthenticationError as e:
        print(f"Authentication error: {e}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)
