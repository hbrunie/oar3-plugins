===========
oar-plugins
===========

This project contains the official oar plugins.
It is also a good place to start if you want to create your own plugin repository.
You are in the `energy_aware` branch. The corresponding documentation is `here <docs/user/energy_budget.rst>`_.

**The documentation to install, and write oar3 plugins is available** (`here <https://oar-3.readthedocs.io/en/latest/admin/extensions.html>`__).

Getting Started
---------------

Building the documentation
~~~~~~~~~~~~~~~~~~~~~~~~~~

First install UV

.. code-block:: bash

   nix develop .
   just htmldoc
   just openhtmldoc

With development
~~~~~~~~~~~~~~~~

To get started with your own plugin development:

You need the following dependencies:

- python3
- `libpq <https://www.postgresql.org/docs/15/index.html>`__ (needed for `psycopg2 <https://www.psycopg.org/docs/install.html>`__)

On NixOS, or using nix to handle dependencies:


.. code-block:: bash

   nix develop . 
   uv run pytest

On debian the following command is sufficient (tested on ):

.. code-block:: bash

   sudo apt install libpq-dev

Install the plugin to run the test locally:

.. code-block:: bash

   # Clone the repo (or fork if you prefer)
   git clone https://github.com/oar-team/oar3-plugins

   cd oar3-plugins

   # We use poetry install the dependencies
   pip install poetry

   # Install the dependencies
   poetry install

   # Dive into a shell containing the newly installed dependencies
   poetry shell

   # Execute the tests
   pytest tests

Now that you are able to run the tests you can start developing your own plugins.
For more information about running OAR, and testing your plugin with an OAR installation please refer to
the official OAR `documentation <https://oar-3.readthedocs.io/en/latest/>`__ (and `the page dedicated to plugins <https://oar-3.readthedocs.io/en/latest/admin/extensions.html>`__).
