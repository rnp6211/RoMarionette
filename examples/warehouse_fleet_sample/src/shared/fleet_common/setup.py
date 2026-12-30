from setuptools import find_packages, setup

package_name = "fleet_common"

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
    description="Shared pure-Python utilities for the warehouse fleet sample.",
    license="Apache-2.0",
)
