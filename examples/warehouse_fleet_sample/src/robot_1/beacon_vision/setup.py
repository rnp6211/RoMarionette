from setuptools import find_packages, setup

package_name = "beacon_vision"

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
    description="Beacon vision subsystem referencing /camera/image_raw and /vision/beacons.",
    license="Apache-2.0",
    entry_points={
        "console_scripts": [
            "beacon_vision_node = beacon_vision.beacon_vision_node:main",
        ],
    },
)
