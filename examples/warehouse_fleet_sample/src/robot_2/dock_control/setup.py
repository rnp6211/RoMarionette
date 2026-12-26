from setuptools import find_packages, setup

package_name = "dock_control"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", [f"resource/{package_name}"]),
        (f"share/{package_name}", ["package.xml"]),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="Marionette Maintainers",
    maintainer_email="dev@example.com",
    description="Dock approach controller referencing /odom, /vision/beacons, and /cmd_vel.",
    license="Apache-2.0",
    entry_points={
        "console_scripts": [
            "dock_control_node = dock_control.dock_control_node:main",
        ],
    },
)
