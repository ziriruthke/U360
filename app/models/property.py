"""
Property collection schema and data access.
"""
from bson.objectid import ObjectId
from .base import BaseModel


class PropertyModel(BaseModel):
    collection_name = 'properties'

    def get_for_admin(self, admin_id):
        return self.find_many({'owner_admin_id': ObjectId(str(admin_id))})


# Module-level singleton
property_model = PropertyModel()
